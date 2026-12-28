"""Run with: python3 -m unittest discover tests

Fixtures are tiny gerber sets generated here. The base board is the real failure,
corrected: a USB-C with four slotted shell tabs and two pegs, a five-hole wire
connector the user solders, an 0402, an IC with an exposed pad, a test pad and a via.
"""
import contextlib
import io
import json
import math
import os
import sys
import tempfile
import unittest
import zipfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import fab_audit as fa  # noqa: E402

FUNCTION = {"copper-top": "Copper,L1,Top", "copper-bottom": "Copper,L2,Bot", "mask-top": "Soldermask,Top", "mask-bottom": "Soldermask,Bot",
            "paste-top": "Paste,Top", "paste-bottom": "Paste,Bot", "silk-top": "Legend,Top", "silk-bottom": "Legend,Bot", "outline": "Profile,NP"}
HARNESS = [(5, 4 + 2.54 * i) for i in range(5)]
TABS = [(16, 2), (24, 2), (16, 6), (24, 6)]
PEGS = [(17, 6.5), (23, 6.5)]


def flash(x, y, ap, fn="SMDPad", comp=None, pin="1"):
    return dict(x=x, y=y, ap=ap, fn=fn, comp=comp, pin=pin)


def gerber(function, items, extra="", attrs=True, end="M02*\n"):
    out = [f"%TF.FileFunction,{function}*%" if attrs else "", "%FSLAX46Y46*%", "%MOMM*%", "%LPD*%", "G01*", "G75*"]
    for i, it in enumerate(items, 10):
        if attrs:
            out.append(f"%TA.AperFunction,{it['fn']}*%")
        out += [f"%ADD{i}{it['ap']}*%", "%TD*%"]
        if attrs and it["comp"]:
            out.append(f"%TO.P,{it['comp']},{it['pin']}*%" if function.startswith("Copper") else f"%TO.C,{it['comp']}*%")
        out += [f"D{i}*", f"X{round(it['x'] * 1e6)}Y{round(it['y'] * 1e6)}D03*", "%TD*%"]
    return "\n".join(out) + "\n" + extra + end


def line(points):
    out = ["%ADD99C,0.1*%", "D99*"]
    for i, (x, y) in enumerate(points):
        out.append(f"X{round(x * 1e6)}Y{round(y * 1e6)}D0{1 if i else 2}*")
    return "\n".join(out) + "\n"


def drill(tools, plated=True, shift=(0, 0)):
    out = ["M48", f"; #@! TF.FileFunction,{'Plated' if plated else 'NonPlated'},1,2,{'PTH' if plated else 'NPTH'}", "FMAT,2", "METRIC"]
    for i, (dia, role, _) in enumerate(tools, 1):
        out += [f"; #@! TA.AperFunction,{'Plated,PTH' if plated else 'NonPlated,NPTH'},{role}", f"T{i}C{dia}"]
    out += ["%", "G90", "G05"]
    for i, (_, _, hits) in enumerate(tools, 1):
        out.append(f"T{i}")
        for h in hits:
            pts = [f"X{h[k] + shift[0]:.3f}Y{h[k + 1] + shift[1]:.3f}" for k in range(0, len(h), 2)]
            out.append("G85".join(pts))
    return "\n".join(out + ["M30"]) + "\n"


class Board:
    """Corrected board; tests break one thing at a time."""

    def __init__(self):
        r1 = [flash(30 + s, 5, "R,0.6X0.6", comp="R1", pin=str(i)) for i, s in enumerate((-.5, .5), 1)]
        u1 = [flash(30 + dx, 14 + dy, "R,0.8X0.4", comp="U1", pin=str(i)) for i, (dx, dy) in enumerate(((-2.5, -.6), (-2.5, .6), (2.5, -.6), (2.5, .6)), 1)]
        ep = [flash(30, 14, "R,2X2", comp="U1", pin="5")]
        usb = [flash(18.5 + i, 7.5, "R,0.3X1", comp="J_USB", pin=f"A{i}") for i in range(4)]
        tht = [flash(x, y, "C,2", "ComponentPad", "J1", str(i)) for i, (x, y) in enumerate(HARNESS, 1)]
        tabs = [flash(x, y, "O,1X2", "ComponentPad", "J_USB", "SH") for x, y in TABS]
        tp = [flash(36, 5, "C,1", comp="TP1")]
        via = [flash(36, 10, "C,0.6", "ViaPad")]
        pegs = [flash(x, y, "C,0.7", comp="J_USB") for x, y in PEGS]
        window = [flash(30 + dx, 14 + dy, "R,0.8X0.8", comp="U1") for dx in (-.5, .5) for dy in (-.5, .5)]
        smt = r1 + u1 + usb
        self.layers = {
            "copper-top": smt + ep + tht + tabs + tp + via, "copper-bottom": tht + tabs + via,
            "mask-top": smt + ep + tht + tabs + tp + pegs, "mask-bottom": tht + tabs + pegs,
            "paste-top": smt + window + tabs, "paste-bottom": [], "silk-top": [], "silk-bottom": [], "outline": []}
        self.layers = {k: [dict(i) for i in v] for k, v in self.layers.items()}
        self.extra = {"outline": line([(0, 0), (40, 0), (40, 20), (0, 20), (0, 0)])}
        self.pth = [("0.300", "ViaDrill", [(36, 10)]), ("1.200", "ComponentDrill", HARNESS),
                    ("0.600", "ComponentDrill", [(x, y - .4, x, y + .4) for x, y in TABS])]
        self.npth = [("0.700", "ComponentDrill", PEGS)]
        self.shift, self.attrs, self.drop, self.raw = (0, 0), True, set(), {}
        self.bom = {"R1": "10k", "U1": "chip", "J_USB": "TYPE-C-31-M-12"}
        self.cpl = {"R1": (30, 5, "top"), "U1": (30, 14, "top"), "J_USB": (20, 4.5, "top")}
        self.args = {"hand": ["J1"]}
        self.text = {}

    def pads(self, layer, comp):
        return [i for i in self.layers[layer] if i["comp"] == comp]

    def files(self):
        f = {}
        for role, items in self.layers.items():
            ext = {"copper": "l", "mask": "s", "paste": "p", "silk": "o"}.get(role.split("-")[0])
            name = f"b.g{role.split('-')[1][0]}{ext}" if ext else "b-Edge_Cuts.gm1"
            f[name] = gerber(FUNCTION[role], items, self.extra.get(role, ""), self.attrs)
            if role in self.drop:
                del f[name]
        f["b-PTH.drl"], f["b-NPTH.drl"] = drill(self.pth, shift=self.shift), drill(self.npth, False, self.shift)
        f.update(self.raw)
        return {k: v for k, v in f.items() if v is not None}

    def write(self, d):
        paths = [os.path.join(d, n) for n in ("g.zip", "bom.csv", "cpl.csv")]
        with zipfile.ZipFile(paths[0], "w") as z:
            for n, t in self.files().items():
                z.writestr(zipfile.ZipInfo(n), t)
        with open(paths[1], "w") as f:
            f.write(self.text.get("bom") or "Comment,Designator\n" + "".join(f"{v},{k}\n" for k, v in self.bom.items()))
        with open(paths[2], "w") as f:
            f.write(self.text.get("cpl") or "Designator,Mid X,Mid Y,Layer,Rotation\n"
                    + "".join(f"{k},{x}mm,{y}mm,{s},0\n" for k, (x, y, s) in self.cpl.items()))
        return paths

    def audit(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            return fa.Audit(*self.write(d), **{**self.args, **kw})


class Case(unittest.TestCase):
    def setUp(self):
        self.b = Board()

    def ids(self, level="FAIL", **kw):
        return {f["id"] for f in getattr(self.b.audit(**kw), "fails" if level == "FAIL" else "warns")}

    def assertFails(self, prefix, **kw):
        ids = self.ids(**kw)
        self.assertTrue(any(i.startswith(prefix) for i in ids), f"{prefix} not in {ids}")

    def assertClean(self, **kw):
        self.assertEqual(self.ids(**kw), set())

    def assertWarns(self, prefix, **kw):
        ids = self.ids("WARN", **kw)
        self.assertTrue(any(i.startswith(prefix) for i in ids), f"{prefix} not in {ids}")


class TheRealFailure(Case):
    def test_as_ordered_fails(self):
        self.b.layers["paste-top"] += self.b.pads("copper-top", "J1")
        self.b.layers["paste-bottom"] += self.b.pads("copper-bottom", "J1") + self.b.pads("copper-bottom", "J_USB")
        self.assertEqual(self.ids(), {"PASTE-ON-HAND-HOLE:J1:top", "PASTE-ON-HAND-HOLE:J1:bottom", "PASTE-OPPOSITE-SIDE:J_USB:bottom"})

    def test_corrected_passes_with_front_tab_warning(self):
        a = self.b.audit()
        self.assertEqual(a.fails, [])
        self.assertEqual([f["id"] for f in a.warns], ["PASTE-IN-HOLE:J_USB:top"])
        self.assertFalse(a.releasable)
        rows = {(r["designator"], r["pin"]): r for r in a.table}
        self.assertEqual(len(a.table), 5 + 4 + 2)
        self.assertEqual(rows["J1", "1"]["who solders"], "user, by hand")
        tab = rows["J_USB", "SH"]
        self.assertEqual((tab["paste top"], tab["paste bottom"], tab["drill"]), ("over hole", "-", "0.60x1.40 slot"))
        self.assertIn("JLC", tab["who solders"])


class PasteOnHoles(Case):
    def test_undeclared_harness_fails(self):
        self.assertFails("UNDECLARED:J1", hand=[])

    def test_unpopulated_hole(self):
        self.assertClean(hand=[], unpopulated=["J1"])
        self.b.layers["paste-top"] += self.b.pads("copper-top", "J1")[:1]
        self.assertFails("PASTE-ON-EMPTY-HOLE:J1:top", hand=[], unpopulated=["J1"])

    def test_unplated_holes(self):
        self.b.layers["paste-bottom"] = [flash(*PEGS[0], "C,0.7", comp="J_USB")]
        self.assertFails("PASTE-ON-UNPLATED-HOLE:J_USB:bottom")

    def test_annular_paste_and_sliver(self):
        self.b.layers["paste-top"].append(flash(*HARNESS[0], "C,2X1.4"))    # ring that misses the hole
        self.assertFails("PASTE-ON-HAND-HOLE:J1:top")
        self.b = Board()
        self.b.layers["paste-top"].append(flash(*HARNESS[0], "R,0.02X1"))   # thinner than the sample grid
        self.assertFails("PASTE-ON-HAND-HOLE:J1:top")

    def test_hand_soldered_tabs_only(self):
        self.assertFails("PASTE-ON-HAND-HOLE:J_USB:top", hand=["J1", "J_USB.SH"])
        self.b.layers["paste-top"] = [i for i in self.b.layers["paste-top"] if not i["ap"].startswith("O")]
        self.assertClean(hand=["J1", "J_USB.SH"])


class SmtRules(Case):
    def test_paste_on_test_pad(self):
        self.b.layers["paste-top"] += self.b.pads("copper-top", "TP1")
        self.assertFails("PASTE-ON-BARE-PAD:TP1")
        self.assertClean(allow_paste=["TP1"])

    def test_fiducial_jumper_and_unpopulated(self):
        for name in ("FID1", "JP1", "R9"):
            with self.subTest(name):
                self.b = Board()
                pad = flash(36, 15, "C,1", comp=name)
                for layer in ("copper-top", "mask-top"):
                    self.b.layers[layer].append(pad)
                self.assertClean(unpopulated=["R9"] if name == "R9" else [])
                self.b.layers["paste-top"].append(pad)
                self.assertFails(f"PASTE-ON-BARE-PAD:{name}", unpopulated=["R9"] if name == "R9" else [])

    def test_missing_paste(self):
        self.b.layers["paste-top"].remove(self.b.pads("paste-top", "R1")[0])
        self.assertFails("NO-PASTE:R1:top")
        self.assertClean(allow_no_paste=["R1.1"])

    def test_missing_mask_opening(self):
        for layer, comp in (("mask-top", "R1"), ("mask-bottom", "J1")):
            with self.subTest(comp):
                self.b = Board()
                self.b.layers[layer].remove(self.b.pads(layer, comp)[0])
                self.assertFails(f"NO-MASK-OPENING:{comp}")

    def test_exposed_pad(self):
        self.assertNotIn("FULL-PASTE-EP:U1:top", self.ids("WARN"))
        self.b.layers["paste-top"].append(flash(30, 14, "R,2X2", comp="U1"))
        self.assertWarns("FULL-PASTE-EP:U1:top")

    def test_via_in_paste(self):
        self.assertNotIn("VIA-IN-PASTE:U1:top", self.ids("WARN"))
        via = flash(30.5, 14.5, "C,0.5", "ViaPad")
        for layer in ("copper-top", "copper-bottom"):
            self.b.layers[layer].append(via)
        self.b.pth[0][2].append((30.5, 14.5))
        self.assertWarns("VIA-IN-PASTE:U1:top")
        self.assertClean()

    def test_clear_polarity_removes_paste(self):
        self.b.extra["paste-top"] = "%LPC*%\n%ADD98R,2X2*%\nD98*\nX29500000Y5000000D03*\n"
        self.assertFails("NO-PASTE:R1:top")


class Lists(Case):
    def test_bom_cpl_mismatch(self):
        del self.b.cpl["R1"]
        self.assertFails("BOM-CPL:R1")
        self.b = Board()
        del self.b.bom["R1"]
        self.assertFails("BOM-CPL:R1")

    def test_hand_part_in_files(self):
        self.b.bom["J1"], self.b.cpl["J1"] = "header", (5, 9.08, "top")
        self.assertEqual({"HAND-IN-BOM:J1", "HAND-IN-CPL:J1"}, self.ids())
        self.assertClean(hand=[])      # JLC solders it instead

    def test_unknown_designator(self):
        self.assertFails("NOT-ON-BOARD:J9", hand=["J1", "J9"])

    def test_wrong_side(self):
        self.b.cpl["R1"] = (30, 5, "bottom")
        self.assertFails("WRONG-SIDE:R1")

    def test_side_option_conflict(self):
        self.assertClean(sides={"J_USB": "top"})
        self.assertFails("WRONG-SIDE:J_USB", sides={"J_USB": "bottom"})

    def test_cpl_origin(self):
        self.b.cpl = {k: (x + 100, y - 50, s) for k, (x, y, s) in self.b.cpl.items()}
        self.assertClean()
        self.assertWarns("CPL-ORIGIN")
        self.b = Board()
        self.b.cpl = {k: (x, -y, s) for k, (x, y, s) in self.b.cpl.items()}
        self.assertFails("CPL-MIRRORED")

    def test_unreadable(self):
        self.b.text["cpl"] = "Designator,Mid X\nR1,3\n"
        self.assertFails("NOT-CHECKED:cpl")
        self.assertFails("NOT-CHECKED:pads")


class LayersAndAlignment(Case):
    def test_missing_layers(self):
        for role in FUNCTION:
            with self.subTest(role):
                self.b = Board()
                self.b.drop = {role}
                self.assertFails(f"MISSING-LAYER:{role}")

    def test_layer_missing_by_choice(self):
        self.b.drop = {"silk-bottom"}
        a = self.b.audit(allow_missing=["silk-bottom"])
        self.assertEqual(a.fails, [])
        self.assertIn("UNCHECKED", next(r for r in a.release() if r["output"] == "silk-bottom")["result"])

    def test_missing_drill_and_inner(self):
        self.b.raw = {"b-PTH.drl": None, "b-NPTH.drl": None}
        self.assertFails("MISSING-LAYER:drill")
        self.b = Board()
        self.assertFails("LAYER-COUNT", layers=4)
        self.assertFails("MISSING-LAYER:copper-inner2", layers=4)

    def test_two_files_for_one_layer(self):
        self.b.raw = {"old.gtp": self.b.files()["b.gtp"]}
        self.assertFails("DUPLICATE-LAYER:paste-top")

    def test_drill_origin_differs(self):
        self.b.shift = (12.7, -3)
        self.b.layers["paste-bottom"] += self.b.pads("copper-bottom", "J1")
        ids = self.ids()
        self.assertIn("MISALIGNED:drill", ids)
        self.assertIn("PASTE-ON-HAND-HOLE:J1:bottom", ids)      # still audited, in the copper's coordinates

    def test_shifted_paste(self):
        for i in self.b.layers["paste-top"]:
            i["x"] += .25
        self.assertFails("MISALIGNED:paste-top")

    def test_outline_elsewhere(self):
        self.b.extra["outline"] = line([(100, 0), (140, 0), (140, 20), (100, 20), (100, 0)])
        self.assertFails("OUTSIDE-OUTLINE")

    def test_missing_hole(self):
        self.b.pth[1] = ("1.200", "ComponentDrill", HARNESS[1:])
        self.assertFails("PAD-WITHOUT-HOLE:J1")


class NeverSilent(Case):
    def test_unsupported_content(self):
        good = self.b.files()
        bad = {
            "unknown command": ("b.gtp", good["b.gtp"].replace("%LPD*%", "%XX1*%")),
            "block aperture": ("b.gtp", good["b.gtp"].replace("%LPD*%", "%LPD*%%ABD50*%%AB*%")),
            "incremental": ("b.gtp", good["b.gtp"].replace("G01*", "G91*")),
            "truncated": ("b.gtp", good["b.gtp"].replace("M02*", "")),
            "garbage tail": ("b.gtp", good["b.gtp"].replace("M02*", "M02*junk")),
            "moire": ("b.gtp", good["b.gtp"].replace("%LPD*%", "%AMM*6,0,0,5,0.5,0.5,2,0.1,5,0*%%ADD70M*%")),
            "drill arc": ("b-PTH.drl", good["b-PTH.drl"].replace("M30", "G02X1Y1A1\nM30")),
            "drill truncated": ("b-PTH.drl", good["b-PTH.drl"].replace("M30", "")),
            "drill no decimals": ("b-PTH.drl", good["b-PTH.drl"].replace("M30", "X1000Y1000\nM30")),
            "unknown file": ("notes.xyz", "?"),
            "unknown layer": ("mystery.gbr", good["b.gtp"].replace("Paste,Top", "Other,Mystery")),
        }
        for name, (file, text) in bad.items():
            with self.subTest(name):
                self.assertNotEqual(text, good.get(file))
                self.b = Board()
                self.b.raw = {file: text}
                self.assertFails("NOT-CHECKED")
                self.assertFalse(self.b.audit().releasable)

    def test_plating_unknown(self):
        t = self.b.files()["b-PTH.drl"].replace("Plated,PTH,", "x,").replace("Plated,1,2,PTH", "")
        self.b.raw = {"b-PTH.drl": None, "all.drl": t}
        self.assertFails("NOT-CHECKED:all.drl")

    def test_no_attributes_needs_a_board(self):
        self.b.attrs = False
        self.assertFails("NOT-CHECKED:pad-names", layers=2)


class KicadBoard(Case):
    def write(self, d, move=0.0):
        """The base board as a .kicad_pcb: y down, offset origin, R1 rotated."""
        ox, oy = 100, 80
        parts, seen = {}, set()
        for side, cu in (("copper-top", "F.Cu"), ("copper-bottom", "B.Cu")):
            for i in self.b.layers[side]:
                key = (i["comp"], i["x"], i["y"])
                if key in seen or not i["comp"]:
                    continue
                seen.add(key)
                kind, layers = ("thru_hole", '"*.Cu"') if i["fn"] == "ComponentPad" else ("smd", f'"{cu}"')
                parts.setdefault(i["comp"], []).append((i["pin"], kind, i["x"], i["y"], layers))
        out = ["(kicad_pcb"]
        for ref, pads in parts.items():
            cx, cy = pads[0][2], pads[0][3]
            rot = 90 if ref == "R1" else 0
            out.append(f'(footprint "lib:{ref}" (layer "F.Cu") (at {ox + cx} {oy - cy} {rot}) (property "Reference" "{ref}")')
            for pin, kind, x, y, layers in pads:
                dx, dy = x - cx, -(y - cy)
                if rot:     # inverse of KiCad's placement rotation
                    dx, dy = -dy, dx
                dx += move if ref == "TP1" else 0
                out.append(f'(pad "{pin}" {kind} circle (at {dx} {dy} {rot}) (size 1 1) (layers {layers}))')
            out.append(")")
        out.append(f'(via (at {ox + 36} {oy - 10}) (size 0.6)) (gr_rect (start {ox} {oy - 20}) (end {ox + 40} {oy}) (layer "Edge.Cuts")))')
        path = os.path.join(d, "b.kicad_pcb")
        with open(path, "w") as f:
            f.write("\n".join(out))
        return path

    def test_names_pads_without_attributes(self):
        self.b.attrs = False
        self.b.layers["paste-bottom"] += self.b.pads("copper-bottom", "J1")[:1]
        with tempfile.TemporaryDirectory() as d:
            ids = self.ids(board=self.write(d), layers=2)
        self.assertEqual(ids, {"PASTE-ON-HAND-HOLE:J1:bottom"})

    def test_agrees_and_detects_stale_export(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertClean(board=self.write(d))
            self.assertFails("BOARD-MISMATCH:TP1", board=self.write(d, move=2.0))


class Parsing(unittest.TestCase):
    def shape(self, body, head=""):
        g = fa.Gerber(f"%FSLAX46Y46*%%MOMM*%{head}G75*G01*{body}M02*")
        return fa.Image(g.objs), g.objs

    def test_region_with_arc_and_cut_in(self):
        img, _ = self.shape("G36*X0Y0D02*X4000000D01*G03X4000000Y4000000I0J2000000D01*G01X0D01*Y0D01*G37*")
        self.assertTrue(img.dark(5.5, 2))
        self.assertFalse(img.dark(5.9, .3))
        img, _ = self.shape("G36*X0Y0D02*X9000000D01*Y9000000D01*X0D01*Y3000000D01*X3000000D01*Y6000000D01*X6000000D01*Y3000000D01*X0D01*Y0D01*G37*")
        self.assertFalse(img.dark(4.5, 4.5))
        self.assertTrue(img.dark(1, 1))

    def test_macros(self):
        head = "%AMRR*0 comment*$3=$1x2*21,1,$1+$3,$2,0,0,$4*1,0,0.5,0,0*%%ADD10RR,1X1X0X90*%"
        img, objs = self.shape("D10*X5000000Y5000000D03*", head)
        self.assertAlmostEqual(objs[0].shape.size[1], 3)     # rotated 90 degrees
        self.assertTrue(img.dark(5, 6.2))
        self.assertFalse(img.dark(5, 5))                     # exposure-off centre
        img, _ = self.shape("D10*X0Y0D03*", "%AMT*7,0,0,4,2,0.5,0*%%ADD10T*%")
        self.assertTrue(img.dark(1.1, 1.1))
        self.assertFalse(img.dark(1.5, 0))
        self.assertFalse(img.dark(.2, .2))
        img, _ = self.shape("D10*X0Y0D03*", "%AMQ*4,1,3,0,0,2,0,0,2,0,0,0*20,1,0.2,-1,0,0,0,0*5,1,6,5,5,1,0*%%ADD10Q*%")
        self.assertTrue(img.dark(.5, .5) and img.dark(-.5, .05) and img.dark(5, 5))

    def test_step_repeat_transform_and_inches(self):
        img, objs = self.shape("%LR90*%D10*%SRX2Y1I10J0*%X0Y0D03*%SR*%", "%ADD10R,4X1*%")
        self.assertEqual(len(objs), 2)
        self.assertTrue(img.dark(10, 1.8) and not img.dark(1.8, 0))
        g = fa.Gerber("%FSLAX24Y24*%%MOIN*%%ADD10C,0.1*%D10*X10000Y0D03*M02*")
        self.assertAlmostEqual(g.objs[0].at[0], 25.4)
        self.assertAlmostEqual(g.objs[0].shape.size[0], 2.54)

    def test_drill_dialects(self):
        head = "M48\n;TYPE=PLATED\n%s\nT1C%s\n%%\nT1\n"
        for unit, dia, hit in (("METRIC,LZ,000.000", "1.0", "X0254Y0127"), ("METRIC,TZ,000.000", "1.0", "X25400Y12700"),
                               ("INCH,TZ", "0.0394", "X10000Y5000"), ("INCH", "0.0394", "X1.0Y0.5")):
            with self.subTest(unit):
                h = fa.excellon("d.drl", head % (unit, dia) + hit + "\nM30\n")[0]
                self.assertTrue(math.dist(h.at, (25.4, 12.7)) < 1e-6)
                self.assertAlmostEqual(h.dia, 1, places=2)
        h = fa.excellon("d.drl", head % ("METRIC", "1.0") + "G00X1.0Y1.0\nM15\nG01X1.0Y3.0\nM16\nG05\nX9.0Y9.0\nM30\n")
        self.assertEqual([x.text for x in h], ["1.00x3.00 slot", "1.00"])

    def test_gerber_format_drill(self):
        g = fa.Gerber("%TF.FileFunction,Plated,1,2,PTH*%%FSLAX46Y46*%%MOMM*%G01*%ADD10C,0.6*%D10*X0Y0D03*X5000000Y0D02*Y1000000D01*M02*")
        self.assertEqual([h.text for h in fa.gerber_drill("d.gbr", g)], ["0.60", "0.60x1.60 slot"])

    def test_layer_names(self):
        for name, role in (("a-F_Paste.gtp", "paste-top"), ("a-b_mask.gbr", "mask-bottom"), ("k-CuTop.gbr", "copper-top"), ("k-SilkBottom.gbr", "silk-bottom"),
                           ("Gerber_TopPasteMaskLayer.GTP", "paste-top"), ("Gerber_BottomSolderMaskLayer.GBS", "mask-bottom"), ("a-in2_cu.gbr", "copper-inner2"),
                           ("Gerber_BoardOutlineLayer.GKO", "outline"), ("Gerber_TopSilkscreenLayer.GTO", "silk-top"), ("b.gbl", "copper-bottom"), ("x.gbr", None)):
            with self.subTest(name):
                self.assertEqual(fa.role_of(name, {}), role)


class Release(Case):
    def run_cli(self, paths, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fa.main([paths[0], "--bom", paths[1], "--cpl", paths[2], "--hand", "J1", *extra])
        return code, out.getvalue()

    def test_decisions_release_and_void(self):
        with tempfile.TemporaryDirectory() as d:
            paths, dec = self.b.write(d), os.path.join(d, "decisions.json")
            code, out = self.run_cli(paths, "--decisions", dec, "--render", d)
            self.assertEqual(code, 0)
            self.assertIn("NOT RELEASED", out)
            with open(os.path.join(d, "paste-bottom.png"), "rb") as f:
                self.assertEqual(f.read(4), b"\x89PNG")
            with open(dec) as f:
                t = json.load(f)
            t["decisions"] = {k: "JLC reflows the front tabs" for k in t["decisions"]}
            with open(dec, "w") as f:
                json.dump(t, f)
            self.assertIn("NOT RELEASED", self.run_cli(paths, "--decisions", dec)[1])     # images not looked at
            t["looked"] = {k: "seen" for k in t["looked"]}
            with open(dec, "w") as f:
                json.dump(t, f)
            self.assertIn("PASS: every row checked", self.run_cli(paths, "--decisions", dec)[1])
            self.b.extra["silk-top"] = line([(1, 1), (2, 2)])
            code, out = self.run_cli(self.b.write(d), "--decisions", dec)
            self.assertIn("void", out)
            self.assertIn("NOT RELEASED", out)

    def test_exit_code_and_hand_is_mandatory(self):
        self.b.layers["paste-bottom"] += self.b.pads("copper-bottom", "J1")
        with tempfile.TemporaryDirectory() as d:
            paths = self.b.write(d)
            self.assertEqual(self.run_cli(paths)[0], 1)
            with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                fa.main([paths[0], "--bom", paths[1], "--cpl", paths[2]])


if __name__ == "__main__":
    unittest.main()
