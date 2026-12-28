#!/usr/bin/env python3
"""Controlled-impedance calculator for JLCPCB stackups. Runs entirely offline.

Stdlib only. A local 2D field solver plus a bundled snapshot of JLC's stackup
tables (data/jlc_stackups.json) reproduces jlcpcb.com/pcb-impedance-calculator.

  impedance.py stackups --layers 4 --thickness 1.6 [--outer 1] [--inner 0.5] [--detail]
  impedance.py width 50 --stackup JLC04161H-7628                      # L1 microstrip
  impedance.py width 90 --stackup JLC04161H-7628 --spacing 6          # differential pair
  impedance.py width 50 --stackup JLC04161H-7628 --gap 8              # coplanar
  impedance.py width 50 --layers 4 --thickness 1.6                    # compare all stackups
  impedance.py z 11.5 --stackup JLC04161H-7628 [--spacing 6] [--gap 8]

Lengths on the command line are mil unless --unit mm.
"""
import argparse
import cmath
import json
import math
import os
import sys

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "jlc_stackups.json")
ETA0 = 376.730313668  # impedance of free space, ohm
MIL = 0.0254  # mm
W_MIN, W_MAX = 2.0, 150.0  # mil, JLC's own search range


# ---- field solver ----------------------------------------------------------
#
# Boundary-element method on total (free + bound) surface charge. Coordinates are
# complex numbers in mil: ground plane at y=0 and the symmetry axis at x=0 are both
# handled with image charges. Conductor panels fix the potential; dielectric panels
# enforce continuity of normal D.

def _graded(a, b, n):
    """n panels from a to b, refined toward both ends."""
    s = [(1 - math.cos(math.pi * i / n)) / 2 for i in range(n + 1)]
    return [(a + (b - a) * p, a + (b - a) * q) for p, q in zip(s, s[1:])]


def _ray(a, b, first, growth):
    """Panels from a to b that start at length `first` and grow geometrically."""
    length, xs, h = abs(b - a), [0.0], first
    while xs[-1] + h < length:
        xs.append(xs[-1] + h)
        h *= growth
    if len(xs) > 1 and length - xs[-1] < h / 3:
        xs[-1] = length
    else:
        xs.append(length)
    return [(a + (b - a) * p / length, a + (b - a) * q / length) for p, q in zip(xs, xs[1:])]


def _solve_linear(rows, rhs):
    n = len(rhs)
    m = [r + [v] for r, v in zip(rows, rhs)]
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(m[k][i]))
        m[i], m[p] = m[p], m[i]
        pivot, tail = m[i][i], m[i][i + 1:]
        for k in range(i + 1, n):
            f = m[k][i] / pivot
            if f:
                m[k][i + 1:] = [x - f * y for x, y in zip(m[k][i + 1:], tail)]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (m[i][n] - sum(p * q for p, q in zip(m[i][i + 1:n], x[i + 1:]))) / m[i][i]
    return x


def _capacitance(conductors, interfaces, symmetry):
    """Free charge on the 1 V conductors in the x>0 half-plane, in units of eps0.

    conductors: (z1, z2, volts, er_adjacent); interfaces: (z1, z2, er_left, er_right).
    symmetry: +1 even, -1 odd (differential) about x=0.
    """
    panels = [p[:2] for p in conductors + interfaces]
    sources = []
    for a, b in panels:
        images = ((a, b, 1), (-a.conjugate(), -b.conjugate(), symmetry),
                  (a.conjugate(), b.conjugate(), -1), (-a, -b, -symmetry))
        length = abs(b - a)
        sources.append([(p, ((q - p) / length).conjugate(), length, sign) for p, q, sign in images])

    log, rows = cmath.log, []
    for i, (a, b) in enumerate(panels):
        z, row = (a + b) / 2, []
        if i < len(conductors):
            for images in sources:
                v = 0.0
                for start, u, length, sign in images:
                    t = (z - start) * u
                    w = t - length
                    v -= sign * ((t * log(t) - w * log(w)).real - length)
                row.append(v / (2 * math.pi))
        else:
            normal = 1j * (b - a) / abs(b - a)
            er_l, er_r = interfaces[i - len(conductors)][2:]
            k = (er_l - er_r) / (er_l + er_r) / math.pi
            for j, images in enumerate(sources):
                e = 0j
                for n, (start, u, length, sign) in enumerate(images):
                    if i == j and n == 0:
                        continue  # a flat panel has no mean normal field on itself
                    t = (z - start) * u
                    e += sign * u * (log(t) - log(t - length))
                row.append(k * (e * normal).real + (i == j))
        rows.append(row)

    charge = _solve_linear(rows, [c[2] for c in conductors] + [0.0] * len(interfaces))
    return sum(q * er * abs(b - a) for q, (a, b, volts, er) in zip(charge, conductors) if volts)


def _build(H1, W1, W2, T1, Er1, H2=None, Er2=None, S1=None, D1=None, C1=None, C2=None, C3=None, CEr=None):
    """Panels for the right half of the cross-section."""
    N = 6  # panels per short edge; doubling it moves results by about 0.1%
    diff, strip, mask = S1 is not None, H2 is not None, C1 is not None
    if strip and mask:
        raise ValueError("solder mask applies to outer layers only")
    above = Er2 if strip else (CEr if mask else 1.0)
    top, taper = H1 + T1, (W1 - W2) / 2
    fine = T1 / N / 2
    x0 = S1 / 2 if diff else 0.0
    xr = x0 + (W1 if diff else W1 / 2)
    reach = 12 * max(H1 + H2 if strip else H1, W1 / 2, D1 or 0)
    if not strip:
        reach = max(reach, 60)
    far = xr + reach
    cond, diel = [], []

    def metal(segments, volts, er):
        cond.extend((p, q, volts, er) for p, q in segments)

    def boundary(segments, er_left, er_right):
        diel.extend((p, q, er_left, er_right) for p, q in segments)

    # Signal trace: a full trapezoid for a pair, half of one when it straddles the axis.
    if diff:
        n = max(2 * N, int(2 * N * min(3, W1 / 8)))
        metal(_graded(complex(x0, H1), complex(xr, H1), n), 1.0, Er1)
        metal(_graded(complex(x0 + taper, top), complex(xr - taper, top), n), 1.0, above)
        metal(_graded(complex(x0, H1), complex(x0 + taper, top), N), 1.0, above)
    else:
        h = min(T1, W1 / 2) / N / 4
        metal(_ray(complex(xr, H1), complex(0, H1), h, 1.4), 1.0, Er1)
        metal(_ray(complex(xr - taper, top), complex(0, top), h, 1.4), 1.0, above)
    metal(_graded(complex(xr, H1), complex(xr - taper, top), N), 1.0, above)

    if D1 is not None:  # coplanar ground pour
        xg = xr + D1
        far = xg + reach
        metal(_ray(complex(xg, H1), complex(far, H1), fine / 2, 1.45), 0.0, Er1)
        metal(_ray(complex(xg + taper, top), complex(far, top), fine / 2, 1.45), 0.0, above)
        metal(_graded(complex(xg, H1), complex(xg + taper, top), N), 0.0, above)
    if strip:  # upper reference plane
        y = H1 + H2
        metal(_ray(complex(0, y), complex(far, y), min(H1, H2) / 3, 1.12), 0.0, 1.0)

    if above != Er1:  # substrate surface
        if diff:
            boundary(_ray(complex(x0, H1), complex(0, H1), fine, 1.35), Er1, above)
        if D1 is not None:
            n = max(2 * N, min(30, int(D1 / T1 * 2)))
            boundary(_graded(complex(xr, H1), complex(xg, H1), n), above, Er1)
        else:
            boundary(_ray(complex(xr, H1), complex(far, H1), fine, 1.35), above, Er1)

    if mask and CEr != 1:
        # Mask surface: C1/C3 over bare substrate, C2 over copper, and C2 on trace
        # sidewalls (JLC doesn't state that one; it fits their results best).
        ytop = top + C2
        if diff and S1 / 2 > C2:
            pts = [complex(0, H1 + C3), complex(x0 - C2, H1 + C3), complex(x0 + taper - C2, ytop)]
        else:
            pts = [complex(0, ytop)]
        pts.append(complex(xr - taper + C2, ytop))
        if D1 is None:
            pts.append(complex(xr + C2, H1 + C1))
            tail = _ray(pts[-1], complex(far, H1 + C1), C2 / 3, 1.35)
        else:
            if D1 > 2 * C2:
                pts += [complex(xr + C2, H1 + C1), complex(xg - C2, H1 + C1), complex(xg + taper - C2, ytop)]
            tail = _ray(pts[-1], complex(far, ytop), C2 / 2, 1.35)
        for a, b in zip(pts, pts[1:]):
            length = abs(b - a)
            if length > 1e-9:
                boundary(_graded(a, b, max(4, min(24, int(length / (0.8 * min(C1, C2))) + 2))), 1.0, CEr)
        boundary(tail, 1.0, CEr)
    return cond, diel, -1 if diff else 1


def impedance(**geometry):
    """(ohms, effective Er). Lengths in mil, named as in JLC's calculator:

    H1/Er1 dielectric under the wide face of the trace; H2/Er2 the other side for inner
    layers (H2 includes copper); W1/W2 wide/narrow trace width; T1 copper; S1 pair
    spacing; D1 gap to coplanar ground; C1/C2/C3/CEr solder mask.
    Differential when S1 is given, coplanar when D1 is given.
    """
    for k, v in geometry.items():
        if v is not None and not v > 0:
            raise ValueError(f"{k} must be positive, got {v}")
    cond, diel, symmetry = _build(**geometry)
    c = _capacitance(cond, diel, symmetry)
    c_air = _capacitance([(a, b, v, 1.0) for a, b, v, _ in cond], [], symmetry)
    # Half-plane charge: half of a single trace (Z = half), or one leg of a pair (Zdiff = 2 Zodd).
    scale = 0.5 if symmetry == 1 else 2.0
    return scale * ETA0 / math.sqrt(c * c_air), c / c_air


# ---- stackups --------------------------------------------------------------

def load():
    with open(DATA, encoding="utf-8") as f:
        return json.load(f)


def find_stackup(db, name):
    for s in db["stackups"]:
        if s["name"].lower() == name.lower():
            return s
    raise ValueError(f"unknown stackup {name!r}; list them with the `stackups` command")


def _flatten(stackup):
    """Top-to-bottom [(copper layer number or None, mm, Er, side of a core or None)]."""
    out, n = [], 0
    for item in stackup["stack"]:
        if item[0] == "core":
            _, top, mid, bot, er, _ = item
            out += [(n + 1, top, None, "top"), (None, mid, er, None), (n + 2, bot, None, "bottom")]
            n += 2
        elif item[0] == "foil":
            n += 1
            out.append((n, item[1], None, None))
        else:
            out.append((None, item[1], item[2], None))
    return out


def derive(db, stackup, layer, ref_up=None, ref_down=None):
    """Heights, copper and mask for a signal layer, following the page's own rules."""
    count = stackup["layers"]
    if not 1 <= layer <= count:
        raise ValueError(f"layer must be 1..{count}")
    outer = layer in (1, count)
    ref_up = None if layer == 1 else (ref_up or layer - 1)
    ref_down = None if layer == count else (ref_down or layer + 1)
    if (ref_up is not None and not 1 <= ref_up < layer) or (ref_down is not None and not layer < ref_down <= count):
        raise ValueError("reference layers must lie above and below the signal layer")

    flat = _flatten(stackup)
    index = {row[0]: i for i, row in enumerate(flat) if row[0]}
    here = index[layer]

    def between(other):
        lo, hi = sorted((here, index[other]))
        rows = flat[lo + 1:hi]
        diel = [(mm, er) for _, mm, er, _ in rows if er]
        er = sum(mm for mm, _ in diel) / sum(mm / er for mm, er in diel)
        return sum(r[1] for r in rows) / MIL, er

    oz = "%g" % stackup["outer_oz" if outer else "inner_oz"]
    side = "outer" if outer else "inner"
    copper, mask = db["copper"][side].get(oz), db["mask"][side].get(oz)
    if not copper:
        raise ValueError(f"JLC publishes no {side} trace geometry for {oz} oz copper")
    out = {"T1": copper["T1"], "etch": copper["etch"], "ref_up": ref_up, "ref_down": ref_down}
    if outer:
        out["H1"], out["er1_material"] = between(ref_down if layer == 1 else ref_up)
        out["mask"] = mask
        return out
    # H1 is the side the wide face of the trace sits on: the core when the layer is
    # part of one, otherwise the side facing the middle of the board.
    core_side = flat[here][3]
    down_is_h1 = core_side == "top" if core_side else layer <= count / 2
    h1_ref, h2_ref = (ref_down, ref_up) if down_is_h1 else (ref_up, ref_down)
    out["H1"], out["er1_material"] = between(h1_ref)
    h2, out["er2_material"] = between(h2_ref)
    out["H2"] = h2 + flat[here][1] / MIL
    return out


def geometry(d, width, spacing=None, gap=None, er=4.3, mask=True):
    """Solver arguments for a derived layer. er=None uses the stackup's own material values."""
    g = {"H1": d["H1"], "T1": d["T1"], "W1": width, "W2": width - d["etch"], "Er1": er or d["er1_material"]}
    if "H2" in d:
        g.update(H2=d["H2"], Er2=er or d["er2_material"])
    elif mask:
        g.update(CEr=3.8, **d["mask"])
    if spacing is not None:
        g["S1"] = spacing
    if gap is not None:
        g["D1"] = gap
    return g


def solve_width(target, make_geometry, w_min=W_MIN, w_max=W_MAX):
    """Trace width giving `target` ohms, or None if it is outside the width range."""
    def error(log_w):
        return impedance(**make_geometry(math.exp(log_w)))[0] - target

    a, b = math.log(w_min), math.log(w_max)
    fa, fb = error(a), error(b)
    if fa * fb > 0:
        return None
    x = b
    for _ in range(60):  # regula falsi, Illinois variant
        x = (a * fb - b * fa) / (fb - fa)
        fx = error(x)
        if abs(fx) < 0.005:
            break
        if fx * fb < 0:
            a, fa = b, fb
        else:
            fa /= 2
        b, fb = x, fx
    return math.exp(x)


# ---- command line ----------------------------------------------------------

def select(db, args):
    if getattr(args, "stackup", None):
        return [find_stackup(db, args.stackup)]
    if not args.layers or not args.thickness:
        raise ValueError("give --stackup, or both --layers and --thickness")
    rows = [s for s in db["stackups"]
            if s["layers"] == args.layers and abs(s["thickness"] - args.thickness) < 1e-6
            and s["outer_oz"] == args.outer and (args.layers == 2 or s["inner_oz"] == args.inner)]
    if not rows:
        raise ValueError("no JLC stackup matches those layers, thickness and copper weights")
    return sorted(rows, key=lambda s: (s["extra_charge"], not s["standard"], s["special"], s["name"]))


def tags(s):
    return ", ".join(t for t, on in (("standard", s["standard"]), ("special", s["special"]),
                                     ("extra charge", s["extra_charge"])) if on)


def cmd_stackups(db, args):
    rows = select(db, args)
    if args.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return
    for s in rows:
        print(f"{s['name']:<20} {s['layers']}L {s['thickness']}mm (finished {s['finished'] or '?'}mm) "
              f"outer {s['outer_oz']:g}oz inner {s['inner_oz']:g}oz  {tags(s)}")
        if args.detail or args.stackup:
            for n, mm, er, _ in _flatten(s):
                print(f"    {'L%d' % n if n else '':<4}{mm:8.4f} mm " + ("copper" if n else f"dielectric Er {er}"))


def cmd_calc(db, args):
    scale = 1 / MIL if args.unit == "mm" else 1.0
    spacing, gap, pitch = (v * scale if v is not None else None for v in (args.spacing, args.gap, args.pitch))
    er = None if args.er == "material" else float(args.er)
    results = []
    for s in select(db, args):
        d = derive(db, s, args.layer, args.ref_up, args.ref_down)

        def make(w):
            return geometry(d, w, pitch - w if pitch else spacing, gap, er, not args.no_mask)

        w_min = max(W_MIN, d["etch"] * 1.05)
        if args.cmd == "width":
            w = solve_width(args.value, make, w_min, min(W_MAX, pitch - 2.5) if pitch else W_MAX)
        else:
            w = args.value * scale
            if w <= d["etch"]:
                raise ValueError(f"width must exceed the {d['etch']} mil etch taper")
        row = {"stackup": s["name"], "tags": tags(s), "layer": args.layer,
               "ref_up": d["ref_up"], "ref_down": d["ref_down"], "width_mil": None}
        if w is not None:
            g = make(w)
            z, er_eff = impedance(**g)
            row.update(width_mil=round(w, 3), width_mm=round(w * MIL, 4), ohms=round(z, 2),
                       er_eff=round(er_eff, 3), geometry_mil={k: round(v, 4) for k, v in g.items()})
        results.append(row)
    if args.json:
        print(json.dumps(results, indent=2))
        return
    kind = ("differential" if spacing or pitch else "single-ended") + (" coplanar" if gap else "")
    r = results[0]
    refs = " and ".join(f"L{x}" for x in (r["ref_up"], r["ref_down"]) if x)
    print(f"{kind}, L{args.layer} referenced to {refs}, Er {args.er}")
    for r in results:
        if r["width_mil"] is None:
            print(f"{r['stackup']:<20} no width between {W_MIN:g} and {W_MAX:g} mil reaches {args.value:g} ohm  {r['tags']}")
            continue
        g = r["geometry_mil"]
        extra = "".join(f"  {label} {g[k]:.2f} mil/{g[k] * MIL:.3f} mm"
                        for label, k in (("spacing", "S1"), ("gap", "D1")) if k in g)
        print(f"{r['stackup']:<20} width {r['width_mil']:.2f} mil/{r['width_mm']:.3f} mm{extra}"
              f"  -> {r['ohms']:.2f} ohm  H1 {g['H1']:.2f} mil  {r['tags']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    pick = argparse.ArgumentParser(add_help=False)
    pick.add_argument("--stackup", help="JLC stackup name, e.g. JLC04161H-7628")
    pick.add_argument("--layers", type=int)
    pick.add_argument("--thickness", type=float, help="nominal board thickness, mm")
    pick.add_argument("--outer", type=float, default=1.0, help="outer copper oz (default 1)")
    pick.add_argument("--inner", type=float, default=0.5, help="inner copper oz (default 0.5)")
    pick.add_argument("--json", action="store_true")
    calc = argparse.ArgumentParser(add_help=False)
    calc.add_argument("--layer", type=int, default=1, help="signal layer (default 1)")
    calc.add_argument("--ref-up", type=int, help="reference layer above (default: adjacent)")
    calc.add_argument("--ref-down", type=int, help="reference layer below (default: adjacent)")
    pair = calc.add_mutually_exclusive_group()
    pair.add_argument("--spacing", type=float, help="differential pair edge-to-edge spacing")
    pair.add_argument("--pitch", type=float, help="differential pair centre-to-centre; spacing follows width")
    calc.add_argument("--gap", type=float, help="gap to coplanar ground")
    calc.add_argument("--no-mask", action="store_true", help="outer layer without solder mask")
    calc.add_argument("--er", default="4.3", help="dielectric constant, or 'material' for the stackup's own (default 4.3, as JLC)")
    calc.add_argument("--unit", choices=("mil", "mm"), default="mil")
    p = sub.add_parser("stackups", parents=[pick], help="list JLC stackups")
    p.add_argument("--detail", action="store_true", help="show the layer build")
    p = sub.add_parser("width", parents=[pick, calc], help="trace width for a target impedance")
    p.add_argument("value", type=float, metavar="OHMS")
    p = sub.add_parser("z", parents=[pick, calc], help="impedance of a given trace width")
    p.add_argument("value", type=float, metavar="WIDTH")
    args = ap.parse_args(argv)
    try:
        db = load()
        (cmd_stackups if args.cmd == "stackups" else cmd_calc)(db, args)
    except ValueError as e:
        sys.exit(f"error: {e}")


if __name__ == "__main__":
    main()
