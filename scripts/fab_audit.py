#!/usr/bin/env python3
"""Audit the manufacturing files themselves (gerbers, drills, BOM, CPL) before upload.

Stdlib only. A clean DRC and a matching re-export do not show that the files are
right; this reads what the fab will read. Run before upload and after any change.

  fab_audit.py gerbers.zip --bom bom.csv --cpl cpl.csv --hand J1,J2 [--unpopulated R9]
               [--board x.kicad_pcb] [--side J1=top] [--render scratch/fab]
               [--decisions fab/decisions.json]

--hand must always be given ("--hand none" if the user solders nothing), so that the
question gets asked. REF or REF.PAD is accepted by --hand, --allow-paste, --allow-no-paste.

Exit 0: no FAIL (WARNs may still need a decision, see the verdict line). Exit 1: FAIL.
"""
import argparse
import collections
import csv
import hashlib
import io
import json
import math
import os
import re
import statistics
import struct
import sys
import zipfile
import zlib

SIDES = ("top", "bottom")
CIRCLE = 48          # polygon segments per circle
COINCIDE = 0.03      # mm, two positions are the same
THERMAL_VIA = 0.5    # mm, largest drill treated as a via when inside an SMT pad
BARE = re.compile(r"^(TP|FID|JP|SJ|MH|MK|H|NT)\d*$", re.I)
BARE_LIB = re.compile(r"test.?p(oin|a)|fiducial|solder.?jumper|mounting.?hole|net.?tie", re.I)


class NotChecked(Exception):
    """Content this script cannot interpret; always reported as a FAIL."""


# ---- geometry (mm) ----------------------------------------------------------

def in_ring(ring, x, y):
    inside, (x1, y1) = False, ring[-1]
    for x2, y2 in ring:
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
        x1, y1 = x2, y2
    return inside


class Shape:
    """Ordered (exposure, ring) primitives; a later one overrides an earlier one."""

    def __init__(self, prims):
        self.prims = prims
        pts = [p for on, ring in prims if on for p in ring]
        if not pts:
            raise NotChecked("aperture with no exposed area")
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.box = (min(xs), min(ys), max(xs), max(ys))
        self._samples = None

    def contains(self, x, y):
        b = self.box
        if not (b[0] <= x <= b[2] and b[1] <= y <= b[3]):
            return False
        for on, ring in reversed(self.prims):
            if in_ring(ring, x, y):
                return bool(on)
        return False

    def map(self, fn):
        return Shape([(on, [fn(x, y) for x, y in ring]) for on, ring in self.prims])

    def moved(self, dx, dy):
        return self.map(lambda x, y: (x + dx, y + dy))

    @property
    def size(self):
        return self.box[2] - self.box[0], self.box[3] - self.box[1]

    @property
    def centre(self):
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    def samples(self, n=16):
        if self._samples is None:
            (w, h), (x0, y0) = self.size, self.box[:2]
            grid = [(x0 + w * (i + .5) / n, y0 + h * (j + .5) / n) for i in range(n) for j in range(n)]
            self._samples = [p for p in grid if self.contains(*p)]
            self.area = w * h * len(self._samples) / n ** 2
            if not self._samples:
                raise NotChecked("pad shape too thin to sample")
        return self._samples


def circle(cx, cy, r):
    return [(cx + r * math.cos(2 * math.pi * i / CIRCLE), cy + r * math.sin(2 * math.pi * i / CIRCLE))
            for i in range(CIRCLE)]


def capsule(p, q, r):
    if math.dist(p, q) < 1e-9:
        return circle(p[0], p[1], r)
    a, n = math.atan2(q[1] - p[1], q[0] - p[0]), CIRCLE // 2
    return ([(q[0] + r * math.cos(a - math.pi / 2 + math.pi * i / n), q[1] + r * math.sin(a - math.pi / 2 + math.pi * i / n)) for i in range(n + 1)]
            + [(p[0] + r * math.cos(a + math.pi / 2 + math.pi * i / n), p[1] + r * math.sin(a + math.pi / 2 + math.pi * i / n)) for i in range(n + 1)])


def hull(points):
    pts = sorted(set(points))

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1])
                                    - (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(reversed(pts))


def rect(w, h, cx=0.0, cy=0.0):
    return [(cx - w / 2, cy - h / 2), (cx + w / 2, cy - h / 2), (cx + w / 2, cy + h / 2), (cx - w / 2, cy + h / 2)]


def rotate(ring, deg):
    c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return [(x * c - y * s, x * s + y * c) for x, y in ring]


# ---- gerber -----------------------------------------------------------------

Obj = collections.namedtuple("Obj", "kind shape dark at path fn comp pin")


def expression(text, var):
    """Aperture-macro arithmetic: + - x / ( ) and $n."""
    toks = re.findall(r"\d*\.?\d+|\$\d+|[-+xX/()]", text)
    if "".join(toks) != text.replace(" ", ""):
        raise NotChecked(f"aperture macro expression {text!r}")
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take():
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def atom():
        t = peek()
        if t is None:
            raise NotChecked(f"aperture macro expression {text!r}")
        take()
        if t in "+-":
            return atom() * (-1 if t == "-" else 1)
        if t == "(":
            v = add()
            if peek() != ")":
                raise NotChecked(f"aperture macro expression {text!r}")
            take()
            return v
        if t[0] == "$":
            return var.get(int(t[1:]), 0.0)
        try:
            return float(t)
        except ValueError:
            raise NotChecked(f"aperture macro expression {text!r}")

    def mul():
        v = atom()
        while peek() in ("x", "X", "/"):
            v = v / atom() if take() == "/" else v * atom()
        return v

    def add():
        v = mul()
        while peek() in ("+", "-"):
            v = v - mul() if take() == "-" else v + mul()
        return v

    v = add()
    if pos != len(toks):
        raise NotChecked(f"aperture macro expression {text!r}")
    return v


def macro_shape(body, params, k):
    var, prims = {i + 1: p for i, p in enumerate(params)}, []
    for st in body:
        st = st.strip()
        if not st or st == "0" or st.startswith("0 "):
            continue
        m = re.fullmatch(r"\$(\d+)=(.+)", st)
        if m:
            var[int(m[1])] = expression(m[2], var)
            continue
        code, *a = [expression(f, var) for f in st.split(",")]
        code = int(code)
        try:
            if code == 1:
                on, ring, rot = a[0], circle(a[2] * k, a[3] * k, a[1] * k / 2), a[4] if len(a) > 4 else 0
                if a[1] == 0:
                    continue
            elif code in (2, 20):
                on, w, x1, y1, x2, y2 = a[0], *(v * k for v in a[1:6])
                rot, d = a[6], math.hypot(x2 - x1, y2 - y1)
                if not w or not d:
                    continue
                nx, ny = -(y2 - y1) / d * w / 2, (x2 - x1) / d * w / 2
                ring = [(x1 + nx, y1 + ny), (x2 + nx, y2 + ny), (x2 - nx, y2 - ny), (x1 - nx, y1 - ny)]
            elif code in (21, 22):
                on, w, h, x, y = a[0], *(v * k for v in a[1:5])
                rot = a[5]
                ring = rect(w, h, x, y) if code == 21 else rect(w, h, x + w / 2, y + h / 2)
            elif code == 4:
                n = int(a[1])
                if len(a) != 2 * n + 5:
                    raise NotChecked("aperture macro outline has the wrong point count")
                on, rot = a[0], a[-1]
                ring = [(a[2 + 2 * i] * k, a[3 + 2 * i] * k) for i in range(n + 1)]
            elif code == 5:
                on, n, x, y, d, rot = a[0], int(a[1]), a[2] * k, a[3] * k, a[4] * k, a[5]
                ring = [(x + d / 2 * math.cos(2 * math.pi * i / n), y + d / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)]
            elif code == 7:
                x, y, ro, ri, g = a[0] * k, a[1] * k, a[2] * k / 2, a[3] * k / 2, a[4] * k / 2
                if g * math.sqrt(2) >= ro:
                    raise NotChecked("aperture macro thermal gap")
                t = math.asin(g / ro)
                quad = [(ro * math.cos(t + (math.pi / 2 - 2 * t) * i / 12), ro * math.sin(t + (math.pi / 2 - 2 * t) * i / 12)) for i in range(13)]
                if g * math.sqrt(2) >= ri:
                    quad.append((g, g))
                else:
                    t = math.asin(g / ri)
                    quad += [(ri * math.cos(math.pi / 2 - t - (math.pi / 2 - 2 * t) * i / 12), ri * math.sin(math.pi / 2 - t - (math.pi / 2 - 2 * t) * i / 12)) for i in range(13)]
                for q in range(4):
                    prims.append((1, rotate([(px + x, py + y) for px, py in rotate(quad, 90 * q)], a[5])))
                continue
            else:
                raise NotChecked(f"aperture macro primitive {code}")
        except (IndexError, ValueError):
            raise NotChecked(f"malformed aperture macro primitive {st!r}")
        prims.append((on, rotate(ring, rot)))
    return Shape(prims)


class Gerber:
    def __init__(self, text):
        self.objs, self.attrs = [], {}
        self.scale = self.fmt = None
        self.macros, self.aps = {}, {}
        self.ta, self.to = {}, {}
        self.x = self.y = 0.0
        self.interp, self.multi, self.op, self.ap = 1, None, None, None
        self.dark, self.tf = True, [None, 0.0, 1.0]
        self.region, self.contour, self.repeat, self.done = False, None, None, False
        text, pos = re.sub(r"[\r\n]", "", text), 0
        for m in re.finditer(r"%([^%]*)%|([^%*]*)\*", text):
            if m.start() != pos:
                break
            pos = m.end()
            if self.done:
                raise NotChecked("data after end of file")
            if m[1] is not None:
                self.extended(m[1])
            else:
                self.word(m[2].strip())
        if text[pos:].strip():
            raise NotChecked(f"unparsed gerber data {text[pos:pos + 40]!r}")
        if not self.done:
            raise NotChecked("no end-of-file code (M02); file may be truncated")

    def attribute(self, st):
        name, *vals = st[2:].split(",")
        vals = [re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m[1], 16)), v) for v in vals]
        if st.startswith("TD"):
            for d in (self.ta, self.to):
                d.clear() if not name else d.pop(name, None)
        else:
            {"TF": self.attrs, "TA": self.ta, "TO": self.to}[st[:2]][name] = vals

    def extended(self, block):
        parts = [p.strip() for p in block.split("*")]
        if parts[-1]:
            raise NotChecked(f"unterminated command {parts[-1][:30]!r}")
        if parts[0].startswith("AM"):
            self.macros[parts[0][2:]] = parts[1:-1]
            return
        for st in parts[:-1]:
            self.command(st)

    def command(self, st):
        c = st[:2]
        if c == "FS":
            m = re.fullmatch(r"FS([LT])AX(\d)(\d)Y\2\3", st)
            if not m:
                raise NotChecked(f"coordinate format {st}")
            self.fmt = (m[1], int(m[2]), int(m[3]))
        elif c == "MO":
            self.scale = {"MOMM": 1.0, "MOIN": 25.4}.get(st)
            if not self.scale:
                raise NotChecked(f"unit {st}")
        elif c == "AD":
            self.aperture(st)
        elif c in ("TF", "TA", "TO", "TD"):
            self.attribute(st)
        elif st in ("LPD", "LPC"):
            self.dark = st == "LPD"
        elif re.fullmatch(r"LM(N|X|Y|XY)", st):
            self.tf[0] = st[2:]
        elif re.fullmatch(r"LR[-+]?[\d.]+", st):
            self.tf[1] = float(st[2:])
        elif re.fullmatch(r"LS[\d.]+", st):
            self.tf[2] = float(st[2:])
        elif c == "SR":
            self.step_repeat(st)
        elif c in ("IN", "LN") or st in ("IPPOS", "ASAXBY", "IR0", "MIA0B0") or re.fullmatch(r"OF(A0*\.?0*)?(B0*\.?0*)?|SF(A1\.?0*)?(B1\.?0*)?", st):
            pass
        else:
            raise NotChecked(f"unsupported gerber command {st[:40]!r}")

    def aperture(self, st):
        m = re.fullmatch(r"ADD(\d+)([A-Za-z_.$][\w.$-]*)(?:,(.*))?", st)
        if not m or not self.scale:
            raise NotChecked(f"aperture definition {st[:40]!r}")
        num, name, k = int(m[1]), m[2], self.scale
        try:
            p = [float(v) for v in re.split("[Xx]", m[3])] if m[3] else []
        except ValueError:
            raise NotChecked(f"aperture definition {st[:40]!r}")
        fn = self.ta.get(".AperFunction", [None])
        if name in ("C", "R", "O", "P"):
            need = {"C": 1, "R": 2, "O": 2, "P": 2}[name]
            if len(p) < need:
                raise NotChecked(f"aperture definition {st[:40]!r}")
            if p[0] == 0 or (name in "RO" and p[1] == 0):
                self.aps[num] = (None, "C", 0.0, fn)
                return
            if name == "C":
                ring = circle(0, 0, p[0] * k / 2)
            elif name == "R":
                ring = rect(p[0] * k, p[1] * k)
            elif name == "O":
                w, h = p[0] * k, p[1] * k
                r, d = min(w, h) / 2, (max(w, h) - min(w, h)) / 2
                ring = capsule((-d, 0), (d, 0), r) if w > h else capsule((0, -d), (0, d), r)
            else:
                need = max(2, min(len(p), 3))
                n, rot = int(p[1]), p[2] if len(p) > 2 else 0
                ring = rotate([(p[0] * k / 2 * math.cos(2 * math.pi * i / n), p[0] * k / 2 * math.sin(2 * math.pi * i / n)) for i in range(n)], rot)
            hole = p[need:]
            if len(hole) > 1:
                raise NotChecked("rectangular aperture hole")
            shape = Shape([(1, ring)] + ([(0, circle(0, 0, hole[0] * k / 2))] if hole and hole[0] else []))
            self.aps[num] = (shape, name, p[0] * k, fn)
        elif name in self.macros:
            self.aps[num] = (macro_shape(self.macros[name], p, k), "macro", None, fn)
        else:
            raise NotChecked(f"undefined aperture macro {name}")

    def step_repeat(self, st):
        if self.repeat:
            start, nx, ny, dx, dy = self.repeat
            block = self.objs[start:]
            for i in range(nx):
                for j in range(ny):
                    if i or j:
                        self.objs += [o._replace(shape=o.shape.moved(i * dx, j * dy), at=(o.at[0] + i * dx, o.at[1] + j * dy),
                                                 path=[(x + i * dx, y + j * dy) for x, y in o.path]) for o in block]
            self.repeat = None
        if st != "SR":
            m = re.fullmatch(r"SRX(\d+)Y(\d+)I([\d.]+)J([\d.]+)", st)
            if not m:
                raise NotChecked(f"step and repeat {st}")
            self.repeat = (len(self.objs), int(m[1]), int(m[2]), float(m[3]) * self.scale, float(m[4]) * self.scale)

    def coord(self, s):
        if not self.fmt or not self.scale:
            raise NotChecked("coordinates before format or unit")
        zeros, i, d = self.fmt
        sign, digits = (-1 if s[0] == "-" else 1), s.lstrip("+-")
        if zeros == "T":
            digits = digits.ljust(i + d, "0")
        return sign * int(digits) / 10 ** d * self.scale

    def word(self, w):
        if not w:
            return
        m = re.match(r"G0?4(?!\d)", w)
        if m:
            c = w[m.end():].strip()
            if c.startswith("#@! T"):    # X2 attributes carried in comments
                self.attribute(c[4:])
            return
        toks = re.findall(r"([A-Z])([-+]?\d+)", w)
        if "".join(a + b for a, b in toks) != w.replace(" ", ""):
            raise NotChecked(f"unsupported gerber word {w[:40]!r}")
        xy, ij, op = {}, {"I": 0.0, "J": 0.0}, None
        for a, b in toks:
            n = int(b)
            if a == "G":
                if n in (1, 2, 3):
                    self.interp = n
                elif n == 36:
                    self.region, self.contour = True, None
                elif n == 37:
                    self.close_contour()
                    self.region = False
                elif n in (74, 75):
                    self.multi = n == 75
                elif n in (70, 71):
                    self.scale = 25.4 if n == 70 else 1.0
                elif n not in (54, 55, 90):
                    raise NotChecked(f"unsupported gerber code G{n:02d}")
            elif a == "D":
                if n < 10:
                    op = n
                elif n not in self.aps:
                    raise NotChecked(f"undefined aperture D{n}")
                else:
                    self.ap = n
            elif a == "M":
                if n not in (0, 2):
                    raise NotChecked(f"unsupported gerber code M{n:02d}")
                if self.region or self.repeat:
                    self.step_repeat("SR") if self.repeat and not self.region else self.fail_open()
                self.done = True
            elif a in "XY":
                xy[a] = self.coord(b)
            elif a in "IJ":
                ij[a] = self.coord(b)
            else:
                raise NotChecked(f"unsupported gerber word {w[:40]!r}")
        if op is None and xy:
            op = self.op if self.op == 1 else None
            if op is None:
                raise NotChecked(f"coordinate without an operation {w[:40]!r}")
        if op is None:
            return
        self.op = op
        new = (xy.get("X", self.x), xy.get("Y", self.y))
        if op == 1:
            self.draw(new, ij["I"], ij["J"])
        elif op == 2:
            self.close_contour()
        elif op == 3:
            self.flash(new)
        else:
            raise NotChecked(f"unsupported operation D{op:02d}")
        self.x, self.y = new

    def fail_open(self):
        raise NotChecked("file ends inside a region")

    def add(self, kind, shape, at, path, fn):
        pin = self.to.get(".P", [])
        comp = (pin or self.to.get(".C") or [None])[0]
        self.objs.append(Obj(kind, shape, self.dark, at, path, fn[0] if fn else None, comp, pin[1] if len(pin) > 1 else None))

    def close_contour(self):
        if self.contour and len(self.contour) > 2:
            shape = Shape([(1, self.contour)])
            self.add("region", shape, shape.centre, self.contour, self.ta.get(".AperFunction"))
        self.contour = None

    def current(self):
        if self.ap is None:
            raise NotChecked("drawing with no aperture selected")
        return self.aps[self.ap]

    def flash(self, at):
        shape, _, _, fn = self.current()
        if self.region:
            raise NotChecked("flash inside a region")
        if shape is None:
            return
        mirror, rot, s = self.tf
        if (mirror, rot, s) not in ((None, 0.0, 1.0), ("N", 0.0, 1.0)):
            mx, my = (-1 if "X" in (mirror or "") else 1), (-1 if "Y" in (mirror or "") else 1)
            c, n = math.cos(math.radians(rot)), math.sin(math.radians(rot))
            shape = shape.map(lambda x, y: (s * (x * mx * c - y * my * n), s * (x * mx * n + y * my * c)))
        self.add("flash", shape.moved(*at), at, [at], fn)

    def draw(self, end, i, j):
        start = (self.x, self.y)
        pts = [start, end] if self.interp == 1 else self.arc(start, end, i, j)
        if self.region:
            self.contour = (self.contour or [start]) + pts[1:]
            return
        shape, kind, dia, fn = self.current()
        if shape is None:
            return
        if kind == "macro" or len(shape.prims) > 1:
            raise NotChecked("drawing with a macro or holed aperture")
        ring = shape.prims[0][1]
        dia = dia * self.tf[2]
        if kind != "C" and (self.tf[1] or self.tf[2] != 1):
            raise NotChecked("drawing with a transformed aperture")
        for p, q in zip(pts, pts[1:]):
            r = capsule(p, q, dia / 2) if kind == "C" else hull([(x + e[0], y + e[1]) for e in (p, q) for x, y in ring])
            self.add("draw", Shape([(1, r)]), ((p[0] + q[0]) / 2, (p[1] + q[1]) / 2), [p, q], fn)

    def arc(self, a, b, i, j):
        cw = self.interp == 2
        if self.multi is None:
            raise NotChecked("arc without G74/G75")

        def sweep(c):
            s = math.atan2(b[1] - c[1], b[0] - c[0]) - math.atan2(a[1] - c[1], a[0] - c[0])
            s = -s if cw else s
            return s % (2 * math.pi)
        if self.multi:
            c = (a[0] + i, a[1] + j)
            s = 2 * math.pi if math.dist(a, b) < 1e-9 else sweep(c)
        else:
            cands = [(a[0] + si * abs(i), a[1] + sj * abs(j)) for si in (1, -1) for sj in (1, -1)]
            cands = [c for c in cands if sweep(c) <= math.pi / 2 + 1e-3]
            if not cands:
                raise NotChecked("invalid single-quadrant arc")
            c = min(cands, key=lambda c: abs(math.dist(a, c) - math.dist(b, c)))
            s = sweep(c)
        r = math.dist(a, c)
        if abs(r - math.dist(b, c)) > 0.05:
            raise NotChecked("arc end point is not on the arc")
        n, t0 = max(2, math.ceil(s / (2 * math.pi) * CIRCLE)), math.atan2(a[1] - c[1], a[0] - c[0])
        return [a] + [(c[0] + r * math.cos(t0 + (-s if cw else s) * m / n), c[1] + r * math.sin(t0 + (-s if cw else s) * m / n)) for m in range(1, n)] + [b]


class Image:
    """Point queries on a layer, honouring draw order and clear polarity."""
    CELL = 1.0

    def __init__(self, objs):
        self.objs, self.grid = objs, collections.defaultdict(list)
        for i, o in enumerate(objs):
            for c in self.cells(o.shape.box):
                self.grid[c].append(i)

    def cells(self, b):
        k = self.CELL
        return [(x, y) for x in range(math.floor(b[0] / k), math.floor(b[2] / k) + 1)
                for y in range(math.floor(b[1] / k), math.floor(b[3] / k) + 1)]

    def dark(self, x, y):
        for i in reversed(self.grid.get((math.floor(x / self.CELL), math.floor(y / self.CELL)), ())):
            o = self.objs[i]
            if o.shape.contains(x, y):
                return o.dark
        return False

    def coverage(self, shape):
        pts = shape.samples()
        return sum(self.dark(*p) for p in pts) / len(pts)

    def near(self, shape):
        return [self.objs[i] for i in sorted({i for c in self.cells(shape.box) for i in self.grid.get(c, ())})]

    def touches(self, shape):
        """Any overlap, including slivers that fall between coverage samples."""
        if self.coverage(shape):
            return True
        for o in self.near(shape):
            for on, ring in o.shape.prims if o.dark else ():
                for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
                    n = max(1, math.ceil(math.hypot(x2 - x1, y2 - y1) / 0.05))
                    for s in range(n):
                        x, y = x1 + (x2 - x1) * s / n, y1 + (y2 - y1) * s / n
                        if shape.contains(x, y) and any(self.dark(x + dx, y + dy) for dx, dy in ((.002, 0), (-.002, 0), (0, .002), (0, -.002))):
                            return True
        return False


# ---- drills -----------------------------------------------------------------

class Hole:
    def __init__(self, a, b, dia, plated, fn, src):
        self.a, self.b, self.dia, self.plated, self.fn, self.src = a, b, dia, plated, fn, src
        self.comp = self.pin = None
        self.move(0, 0)

    def move(self, dx, dy):
        self.a, self.b = (self.a[0] + dx, self.a[1] + dy), (self.b[0] + dx, self.b[1] + dy)
        self.at = ((self.a[0] + self.b[0]) / 2, (self.a[1] + self.b[1]) / 2)
        self.shape = Shape([(1, capsule(self.a, self.b, self.dia / 2))])

    @property
    def text(self):
        d = math.dist(self.a, self.b)
        return f"{self.dia:.2f}" if d < 1e-6 else f"{self.dia:.2f}x{d + self.dia:.2f} slot"


def plating(name, function):
    f = (function or "").lower()
    if f.startswith("mixed"):
        return None
    if f.startswith("nonplated"):
        return False
    if f.startswith("plated"):
        return True
    n = os.path.basename(name).lower()
    if re.search(r"npth|non.?plated", n):
        return False
    return True if re.search(r"pth|plated", n) else None


def excellon(name, text):
    k = mode = zeros = digits = None
    tools, holes, plated = {}, [], plating(name, None)
    header, ended, cur, x, y, routing, down, fn, function = False, False, None, 0.0, 0.0, False, False, None, None

    def num(s):
        if "." in s:
            return float(s) * k
        if not digits or not zeros:
            raise NotChecked("drill coordinates have no decimal point and no stated format")
        sign, d = (-1 if s[0] == "-" else 1), s.lstrip("+-")
        d = d.rjust(sum(digits), "0") if zeros == "TZ" else d.ljust(sum(digits), "0")
        return sign * int(d) / 10 ** digits[1] * k

    for raw in text.splitlines():
        ln = raw.strip()
        if not ln:
            continue
        if ln.startswith(";"):
            m = re.search(r"TF\.FileFunction,([^*]+)", ln)
            if m:
                function, plated = m[1], plating(name, m[1])
            m = re.search(r"TA\.AperFunction,([^*]+)", ln)
            if m:
                fn = m[1].split(",")
            if "TD" in ln.split():
                fn = None
            m = re.search(r"(?:FORMAT=\{|FILE_FORMAT=)(\d):(\d)", ln)
            if m:
                digits = (int(m[1]), int(m[2]))
            if "suppress leading" in ln:
                zeros = "TZ"
            elif "suppress trailing" in ln:
                zeros = "LZ"
            t = re.search(r"TYPE=(NON_)?PLATED", ln)
            if t:
                plated = not t[1]
            continue
        if ended:
            raise NotChecked("drill data after end of file")
        if ln == "M48":
            header = True
        elif ln in ("%", "M95"):
            header = False
        elif re.fullmatch(r"(METRIC|INCH)(,[LT]Z)?(,0+\.0+)?", ln):
            k = 1.0 if ln.startswith("METRIC") else 25.4
            m = re.search(r",([LT]Z)", ln)
            zeros = m[1] if m else zeros
            m = re.search(r",(0+)\.(0+)", ln)
            digits = (len(m[1]), len(m[2])) if m else digits or ((3, 3) if k == 1 else (2, 4))
        elif ln in ("M71", "M72"):
            k = 1.0 if ln == "M71" else 25.4
        elif re.fullmatch(r"FMAT,2|ICI,OFF|G90|VER,\d+", ln):
            pass
        elif re.fullmatch(r"T\d+(?=.*C)([CFS][\d.]+)+", ln):
            if k is None:
                raise NotChecked("drill size before a unit")
            tools[int(re.match(r"T(\d+)", ln)[1])] = (float(re.search(r"C([\d.]+)", ln)[1]) * k, fn, plated)
        elif header:
            raise NotChecked(f"unsupported drill header {ln[:40]!r}")
        elif re.fullmatch(r"T\d+", ln):
            t = int(ln[1:])
            if t and t not in tools:
                raise NotChecked(f"undefined drill tool {ln}")
            cur = tools.get(t)
        elif ln == "G05":
            routing = False
        elif ln == "M15":
            down = True
        elif ln in ("M16", "M17"):
            down = False
        elif ln in ("M30", "M00", "M0"):
            ended = True
        else:
            m = re.fullmatch(r"(G0?[01])?((?:[XY][-+]?[\d.]+)+)(?:G85((?:[XY][-+]?[\d.]+)+))?", ln)
            if not m:
                raise NotChecked(f"unsupported drill command {ln[:40]!r}")
            if cur is None or k is None:
                raise NotChecked("drill hit before a tool or unit")
            dia, tfn, tpl = cur
            pl = tpl if tpl is not None else (None if not tfn else tfn[0] == "Plated" if tfn[0] in ("Plated", "NonPlated") else None)
            if pl is None:
                raise NotChecked("cannot tell whether these holes are plated")

            def at(s, x, y):
                d = dict(re.findall(r"([XY])([-+]?[\d.]+)", s))
                return (num(d["X"]) if "X" in d else x), (num(d["Y"]) if "Y" in d else y)
            old, (x, y) = (x, y), at(m[2], x, y)
            start = (x, y)
            role = tfn[2] if tfn and len(tfn) > 2 else None
            if m[3]:
                x, y = at(m[3], x, y)
                holes.append(Hole(start, (x, y), dia, pl, role, name))
            elif m[1] and m[1][-1] == "0":
                routing = True
            elif m[1] or routing:
                if not down:
                    raise NotChecked("routing move with the tool up")
                holes.append(Hole(old, (x, y), dia, pl, role, name))
            else:
                holes.append(Hole(start, start, dia, pl, role, name))
    if not ended:
        raise NotChecked("no end-of-file code (M30); file may be truncated")
    return holes


def gerber_drill(name, g):
    pl = plating(name, ",".join(g.attrs.get(".FileFunction", [])))
    if pl is None:
        raise NotChecked("cannot tell whether these holes are plated")
    out = []
    for o in g.objs:
        if o.kind == "region" or not o.dark:
            raise NotChecked("region or clear polarity in a drill layer")
        w = min(o.shape.size) if o.kind == "flash" else min(math.dist(p, q) for p, q in zip(o.shape.prims[0][1][:1], o.shape.prims[0][1][CIRCLE // 2:]))
        a, b = o.path[0], o.path[-1]
        if o.kind == "flash" and abs(o.shape.size[0] - o.shape.size[1]) > 0.01:
            raise NotChecked("non-round flash in a drill layer")
        out.append(Hole(a, b, w, pl, o.fn, name))
    return out


# ---- KiCad board, BOM and CPL -----------------------------------------------

def sexpr(text):
    root, stack = [], []
    cur = root
    for m in re.finditer(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', text):
        if m[2] == "(":
            stack.append(cur)
            cur.append([])
            cur = cur[-1]
        elif m[2] == ")":
            if not stack:
                raise NotChecked("unbalanced KiCad board file")
            cur = stack.pop()
        else:
            cur.append(m[1] if m[1] is not None else m[3])
    if stack or not root:
        raise NotChecked("unbalanced KiCad board file")
    return root[0]


def load_board(text):
    """Pads as (ref, pin, type, x, y, sides), y up; plus outline points and part info."""
    root = sexpr(text)
    if root[0] != "kicad_pcb":
        raise NotChecked("--board is not a .kicad_pcb file")

    def get(n, key):
        return next((c for c in n if isinstance(c, list) and c and c[0] == key), None)

    pads, edge, parts = [], [], {}

    def outline(n, place):
        layer = get(n, "layer")
        if not layer or layer[1] != "Edge.Cuts" or not re.match(r"(gr|fp)_(line|arc|rect|circle|curve|poly)", n[0]):
            return
        pts = [(float(c[1]), float(c[2])) for c in n if isinstance(c, list) and c and c[0] in ("start", "mid", "end", "center")]
        if n[0].endswith("circle"):
            (cx, cy), r = pts[0], math.dist(pts[0], pts[1])
            pts = [(cx - r, cy - r), (cx + r, cy + r)]
        elif get(n, "pts"):
            pts = [(float(c[1]), float(c[2])) for c in get(n, "pts")[1:] if c[0] == "xy"]
        edge.extend(place(*p) for p in pts)

    for n in root[1:]:
        if not isinstance(n, list) or not n:
            continue
        outline(n, lambda x, y: (x, -y))
        if n[0] == "via":
            at = get(n, "at")
            pads.append((None, None, "via", float(at[1]), -float(at[2]), SIDES))
        if n[0] not in ("footprint", "module"):
            continue
        at = [float(v) for v in get(n, "at")[1:4] if v != "unlocked"]
        a = math.radians(at[2] if len(at) > 2 else 0)

        def place(x, y, at=at, a=a):
            return at[0] + x * math.cos(a) + y * math.sin(a), -(at[1] - x * math.sin(a) + y * math.cos(a))
        ref = next((c[2] for c in n if isinstance(c, list) and len(c) > 2 and c[0] in ("property", "fp_text") and c[1] in ("Reference", "reference")), "?")
        parts[ref] = {"side": "bottom" if get(n, "layer")[1].startswith("B") else "top", "lib": n[1], "at": place(0, 0)}
        for c in n:
            if not isinstance(c, list) or not c:
                continue
            outline(c, place)
            if c[0] == "pad":
                layers = (get(c, "layers") or [0])[1:]
                sides = tuple(s for s, l in zip(SIDES, ("F.Cu", "B.Cu")) if l in layers or "*.Cu" in layers or "F&B.Cu" in layers)
                p = get(c, "at")
                if sides or "thru_hole" in c[2]:
                    pads.append((ref, c[1], c[2], *place(float(p[1]), float(p[2])), sides))
    return pads, edge, parts


def table(text, what, want):
    rows = list(csv.reader(io.StringIO(text), delimiter=max(",;\t", key=text.splitlines()[0].count) if text.strip() else ","))
    if not rows:
        raise NotChecked(f"{what} is empty")
    head = [h.strip().lower() for h in rows[0]]
    cols = {}
    for key, names in want.items():
        cols[key] = next((i for i, h in enumerate(head) if h in names), None)
        if cols[key] is None:
            raise NotChecked(f"{what} has no {key} column")
    out = []
    for r in rows[1:]:
        if any(c.strip() for c in r):
            if len(r) <= max(cols.values()):
                raise NotChecked(f"{what} has a short row {r}")
            out.append({c: r[i].strip() for c, i in cols.items()})
    return out


def load_bom(text):
    return [d for r in table(text, "BOM", {"designator": ("designator", "designators", "reference", "references", "refdes")})
            for d in re.split(r"[,;\s]+", r["designator"]) if d]


def length(s):
    m = re.fullmatch(r"([-+]?[\d.]+)\s*(mm|mil|in)?", s, re.I)
    if not m:
        raise NotChecked(f"CPL coordinate {s!r}")
    return float(m[1]) * {"mil": 0.0254, "in": 25.4}.get((m[2] or "mm").lower(), 1.0)


def load_cpl(text):
    out = []
    for r in table(text, "CPL", {"designator": ("designator", "ref", "refdes"), "x": ("mid x", "posx", "x", "center-x(mm)"),
                                 "y": ("mid y", "posy", "y", "center-y(mm)"), "layer": ("layer", "side"), "rot": ("rotation", "rot")}):
        side = {"t": "top", "f": "top", "b": "bottom"}.get(r["layer"][:1].lower())
        if not side:
            raise NotChecked(f"CPL layer {r['layer']!r} for {r['designator']}")
        try:
            float(r["rot"])
        except ValueError:
            raise NotChecked(f"CPL rotation {r['rot']!r} for {r['designator']}")
        out.append((r["designator"], length(r["x"]), length(r["y"]), side))
    return out


# ---- layer roles ------------------------------------------------------------

NAMES = [("paste-%s", r"[_.-]%s[_.]?paste|paste.?%t|%t.?paste|\.g%xp$"), ("mask-%s", r"[_.-]%s[_.]?mask|mask.?%t|%t.?(solder|mask)|\.g%xs$"),
         ("silk-%s", r"[_.-]%s[_.]?silk|silk\w*?.?%t|%t.?(silk|overlay)|\.g%xo$"), ("copper-%s", r"[_.-]%s[_.]?cu\b|cu.?%t|%t.?(layer|copper)|\.g%xl$")]


def role_of(name, attrs):
    f = attrs.get(".FileFunction")
    if f:
        side = {"Top": "top", "Bot": "bottom"}.get(f[-1] if f[0] != "Copper" else (f[2] if len(f) > 2 else ""))
        if f[0] == "Copper":
            return f"copper-{side}" if side else f"copper-inner{int(f[1][1:]) - 1}"
        if f[0] in ("Paste", "Soldermask", "Legend") and side:
            return {"Paste": "paste", "Soldermask": "mask", "Legend": "silk"}[f[0]] + "-" + side
        if f[0] == "Profile":
            return "outline"
        return "drill" if f[0] in ("Plated", "NonPlated") else None
    n = os.path.basename(name).lower()
    if re.search(r"edge.?cuts|outline|profile|\.gko$|\.gm1$|\.gml$", n):
        return "outline"
    for role, pat in NAMES:
        for side, s, t, x in (("top", "f", "top", "t"), ("bottom", "b", "(?:bottom|bot)", "b")):
            if re.search(pat.replace("%s", s).replace("%t", t).replace("%x", x), n):
                return role % side
    m = re.search(r"in(\d+)[_.]cu|inner\D*(\d+)|\.gp?(\d+)$", n)
    return f"copper-inner{next(int(g) for g in m.groups() if g)}" if m else None


# ---- audit ------------------------------------------------------------------

class Pad:
    def __init__(self, o, side):
        self.shape, self.at, self.side, self.fn, self.comp, self.pin = o.shape, o.at, side, o.fn, o.comp, o.pin
        self.kind = {"ViaPad": "via", "ComponentPad": "tht", "WasherPad": "npth", "SMDPad": "smd", "BGAPad": "smd", "ConnectorPad": "smd",
                     "CastellatedPad": "smd", "HeatsinkPad": "any", "TestPad": "any", "FiducialPad": "smd"}.get(o.fn)
        self.board = None


def best_offset(a, b):
    """(fraction of a already on a b point, best shift, fraction on a b point after it)."""
    a = a[::max(1, len(a) // 300)]
    grid = collections.defaultdict(list)
    for p in b:
        grid[round(p[0] / .1), round(p[1] / .1)].append(p)

    def score(dx, dy):
        n = 0
        for x, y in a:
            x, y = x + dx, y + dy
            gx, gy = round(x / .1), round(y / .1)
            n += any(math.dist((x, y), q) <= COINCIDE for i in (-1, 0, 1) for j in (-1, 0, 1) for q in grid.get((gx + i, gy + j), ()))
        return n / len(a)
    zero = score(0, 0)
    if zero >= .9:
        return zero, (0, 0), zero
    votes = collections.Counter((round((q[0] - p[0]) / .02), round((q[1] - p[1]) / .02)) for p in a for q in b)
    shift = max(((dx * .02, dy * .02) for (dx, dy), _ in votes.most_common(8)), key=lambda s: score(*s))
    return zero, shift, score(*shift)


def listed(names, comp, pin):
    return comp in names or f"{comp}.{pin}" in names


class Audit:
    def __init__(self, zip_path, bom_path, cpl_path, hand=(), unpopulated=(), board=None, sides=None, allow_paste=(),
                 allow_no_paste=(), allow_missing=(), ignore=(), layers=None, decisions=None):
        self.hand, self.unpop = set(hand), set(unpopulated)
        self.allow_paste, self.allow_no_paste = set(allow_paste), set(allow_no_paste)
        self.allow_missing, self.ignore, self.want_layers = set(allow_missing), ignore, layers
        self.sides, self.found, self.table, self.ignored, self.marks = dict(sides or {}), {}, [], [], []
        self.files, self.holes, self.pads, self.bparts, self.bpads = {}, [], [], {}, []
        self.outline, self.complete, self.gerber_comps, self.warned_attr = None, False, set(), False
        blobs = {}
        for key, path in (("zip", zip_path), ("bom", bom_path), ("cpl", cpl_path)):
            with open(path, "rb") as f:
                blobs[key] = f.read()
        self.sha = {k: hashlib.sha256(v).hexdigest() for k, v in blobs.items()}
        self.decisions, self.looked = {}, {}
        self.load_decisions(decisions)
        self.load_zip(blobs["zip"])
        self.bom = self.guard("bom", lambda: load_bom(blobs["bom"].decode("utf-8-sig")))
        self.cpl = self.guard("cpl", lambda: load_cpl(blobs["cpl"].decode("utf-8-sig")))
        if board:
            with open(board, encoding="utf-8") as f:
                text = f.read()
            got = self.guard("copper-top", lambda: load_board(text))
            if got:
                self.bpads, self.bedge, self.bparts = got
        self.has_board = bool(board)
        self.run()

    # findings
    def add(self, level, code, rows, text, comp=None, side=None, pin=None, at=None):
        key = ":".join(x for x in (code, comp, side) if x)
        f = self.found.setdefault((level, key), {"level": level, "id": key, "rows": set(), "text": text, "pins": []})
        f["rows"].update([rows] if isinstance(rows, str) else rows)
        if pin is not None and pin not in f["pins"]:
            f["pins"].append(pin)
        if at and level == "FAIL":
            self.marks.append((side, at))

    def guard(self, row, fn):
        try:
            return fn()
        except NotChecked as e:
            self.add("FAIL", "NOT-CHECKED", row, f"not checked: {e}", comp=row)
        except (ValueError, IndexError, KeyError, TypeError, ZeroDivisionError, UnicodeDecodeError) as e:
            self.add("FAIL", "NOT-CHECKED", row, f"not checked: could not parse ({type(e).__name__}: {e})", comp=row)

    @property
    def findings(self):
        return sorted(self.found.values(), key=lambda f: (f["level"], f["id"]))

    @property
    def fails(self):
        return [f for f in self.findings if f["level"] == "FAIL"]

    @property
    def warns(self):
        return [f for f in self.findings if f["level"] == "WARN"]

    @property
    def undecided(self):
        return [f for f in self.warns if not self.decisions.get(f["id"])]

    def load_decisions(self, path):
        self.decision_note = None
        if not path or not os.path.exists(path):
            return
        with open(path) as f:
            d = json.load(f)
        if d.get("sha256") != self.sha:
            self.decision_note = "decisions file is for different files; all its decisions are void; move it away and rerun for a new template"
            return
        clean = lambda m: {k: v.strip() for k, v in m.items() if isinstance(v, str) and v.strip()}
        self.decisions, self.looked = clean(d.get("decisions", {})), clean(d.get("looked", {}))

    # loading
    def load_zip(self, blob):
        try:
            z = zipfile.ZipFile(io.BytesIO(blob))
            names = [n for n in z.namelist() if not n.endswith("/") and not n.startswith("__MACOSX") and not n.endswith(".DS_Store")]
            data = {n: z.read(n).decode("utf-8", "replace") for n in names}
        except zipfile.BadZipFile:
            self.add("FAIL", "NOT-CHECKED", "zip", "not checked: not a readable zip file")
            return
        self.attrs, self.drill_files = {}, []
        for n, text in data.items():
            head = text.lstrip()[:4000]
            if any(re.search(p, n) for p in self.ignore):
                self.ignored.append(n + " (--ignore)")
            elif re.match(r"(;.*\s+)*M48", head):
                holes = self.guard(n, lambda: excellon(n, text))
                self.drill_files.append(n)
                self.holes += holes or []
            elif "%FS" in head or "%MO" in head:
                g = self.guard(n, lambda: Gerber(text))
                role = role_of(n, g.attrs if g else {})
                if not g:
                    if role:
                        self.files[role] = (n, None)
                elif role == "drill":
                    self.drill_files.append(n)
                    self.holes += self.guard(n, lambda: gerber_drill(n, g)) or []
                elif role is None:
                    self.add("FAIL", "NOT-CHECKED", n, "not checked: cannot tell which layer this is (--ignore PATTERN if the fab does not need it)", comp=n)
                elif role in self.files:
                    self.add("FAIL", "DUPLICATE-LAYER", role, f"{self.files[role][0]} and {n} are both {role}", comp=role)
                else:
                    self.files[role] = (n, g)
                    self.attrs[role] = g.attrs
            elif re.search(r"\.(gbrjob|pdf|md|csv|svg|png|json|html?)$", n, re.I):
                if n.endswith(".gbrjob"):
                    m = re.search(r'"LayerNumber"\s*:\s*(\d+)', text)
                    self.job_layers = int(m[1]) if m else None
                self.ignored.append(n)
            else:
                self.add("FAIL", "NOT-CHECKED", n, "not checked: unrecognised file", comp=n)

    def objs(self, role):
        return self.files[role][1].objs if self.files.get(role, (0, None))[1] else []

    def check_layers(self):
        count = self.want_layers or getattr(self, "job_layers", None)
        for a in getattr(self, "attrs", {}).values():
            f = a.get(".FileFunction", [])
            if f and f[0] == "Copper" and f[2:3] == ["Bot"]:
                n = int(f[1][1:])
                if count and count != n:
                    self.add("FAIL", "LAYER-COUNT", "copper-bottom", f"bottom copper says {n} layers, expected {count}")
                count = count or n
        if not count:
            self.add("FAIL", "NOT-CHECKED", "copper-bottom", "not checked: files do not state the copper layer count; pass --layers N", comp="layer-count")
            count = 2 + sum(r.startswith("copper-inner") for r in self.files)
        self.required = ["copper-top"] + [f"copper-inner{i}" for i in range(1, count - 1)] + ["copper-bottom"]
        for r in self.files:
            if r.startswith("copper-inner") and r not in self.required:
                self.add("FAIL", "LAYER-COUNT", r, f"{r} present on a {count}-layer board", comp=r)
        self.required += [f"{k}-{s}" for k in ("mask", "paste", "silk") for s in SIDES] + ["outline"]
        for r in self.required:
            if r not in self.files and r not in self.allow_missing:
                self.add("FAIL", "MISSING-LAYER", r, f"{r} is not in the zip", comp=r)
        if not getattr(self, "drill_files", None):
            self.add("FAIL", "MISSING-LAYER", "drill", "no drill file in the zip", comp="drill")

    # alignment
    def check_outline(self):
        pts = [p for o in self.objs("outline") for p in o.path]
        if not pts:
            self.add("FAIL", "OUTLINE", "outline", "outline layer is empty")
            return
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        self.outline = b = (min(xs), min(ys), max(xs), max(ys))
        for role in self.required:
            objs = [o for o in self.objs(role) if o.dark]
            if role.startswith("silk"):
                objs = [o._replace(at=s) for o in objs[:1] for s in [Shape([(1, [p for q in objs for p in q.shape.prims[0][1]])]).centre]]
            out = [o for o in objs if not (b[0] - .2 <= o.at[0] <= b[2] + .2 and b[1] - .2 <= o.at[1] <= b[3] + .2)]
            if out:
                self.add("FAIL", "OUTSIDE-OUTLINE", {role, "outline"}, f"{len(out)} item(s) centred outside the board outline, e.g. at {fmt(out[0].at)}", comp=role)

    def align(self, row, a, b, against, shapes=()):
        """Compare positions of two layers; returns a shift that would line them up."""
        if not a:
            return None
        zero, shift, best = best_offset(a, b) if b else (0, (0, 0), 0)
        if zero >= .3 and best < 2 * zero:
            return None
        if best >= .5 and best * len(a) >= 3 and math.hypot(*shift) > COINCIDE:
            self.add("FAIL", "MISALIGNED", row, f"shifted by {fmt(shift)} mm from {against}: different file origins", comp=row)
            return shift
        if sum(any(s.contains(*p) for s in shapes) for p in a) < .5 * len(a):
            self.add("FAIL", "MISALIGNED", row, f"not checked: positions do not match {against}", comp=row)
        return None

    def check_alignment(self):
        shapes = [p.shape for p in self.pads]
        for src in sorted({h.src for h in self.holes}):
            hs = [h for h in self.holes if h.src == src]
            shift = self.align("drill", [h.at for h in hs if h.plated], [p.at for p in self.pads], "the copper pads", shapes)
            if shift:   # keep auditing in the copper's coordinates
                for h in hs:
                    h.move(*shift)
        for side in SIDES:
            pads = [p for p in self.pads if p.side == side]
            hole_pts = [h.at for h in self.holes]
            for kind in ("mask", "paste"):
                role = f"{kind}-{side}"
                self.align(role, [o.at for o in self.objs(role) if o.dark and o.kind != "draw"],
                           [p.at for p in pads] + hole_pts, f"copper-{side}", [p.shape for p in pads] + [h.shape for h in self.holes])
        for role in self.required:
            if role.startswith("copper-inner"):
                self.align(role, [o.at for o in self.objs(role) if o.kind == "flash" and o.dark], [h.at for h in self.holes], "the drills",
                           [h.shape for h in self.holes])
        b = self.outline
        for h in self.holes:
            if b and not (b[0] - .2 <= h.at[0] <= b[2] + .2 and b[1] - .2 <= h.at[1] <= b[3] + .2):
                self.add("FAIL", "OUTSIDE-OUTLINE", {"drill", "outline"}, f"hole outside the board outline, e.g. at {fmt(h.at)}", comp="drill")

    # attribution
    def find_pads(self):
        for side in SIDES:
            for o in self.objs(f"copper-{side}"):
                if o.dark and (o.kind == "flash" or (o.fn or "").endswith("Pad")):
                    self.pads.append(Pad(o, side))

    def match_board(self):
        if not self.bpads:
            return
        gp = [p.at for p in self.pads] + [h.at for h in self.holes]
        bp = [(x, y) for *_, x, y, _ in self.bpads]
        zero, shift, best = best_offset(bp, gp)
        if best < .5:
            self.add("FAIL", "BOARD-MISMATCH", "copper-top", "the KiCad board does not match these gerbers")
            return
        shift = (0, 0) if zero == best else shift
        exact = [(q[0] - p[0], q[1] - p[1]) for p in bp for q in gp if abs(q[0] - p[0] - shift[0]) < .03 and abs(q[1] - p[1] - shift[1]) < .03]
        shift = tuple(statistics.median(e[i] for e in exact) for i in (0, 1))
        self.bshift = shift
        for part in self.bparts.values():
            part["at"] = (part["at"][0] + shift[0], part["at"][1] + shift[1])
        near = collections.defaultdict(list)
        for i, p in enumerate(self.pads):
            for c in Image.cells(Image, p.shape.box):
                near[c].append(p)
        for ref, pin, typ, x, y, sides in self.bpads:
            x, y = x + shift[0], y + shift[1]
            kind = {"via": "via", "thru_hole": "tht", "np_thru_hole": "npth"}.get(typ, "smd")
            for side in sides if kind != "npth" else ():
                hits = [p for p in near.get((math.floor(x), math.floor(y)), ()) if p.side == side and p.shape.contains(x, y)]
                hits = [p for p in hits if math.dist(p.at, (x, y)) < .05] or hits
                if not hits:
                    self.add("FAIL", "BOARD-MISMATCH", f"copper-{side}", f"board pad has no copper in the gerbers at {fmt((x, y))}; stale export?", ref or "via", side, pin)
                for p in hits[:1] if kind != "via" else hits:
                    if p.comp and ref and p.comp != ref:
                        self.add("FAIL", "BOARD-MISMATCH", f"copper-{side}", f"gerber says {p.comp}, board says {ref}", ref, side, pin)
                    if p.board is None or kind != "via":
                        p.board = (ref, pin)
                        p.comp, p.pin, p.kind = ref or p.comp, pin if ref else p.pin, kind if ref or not p.comp else p.kind
            if kind in ("tht", "npth", "via"):
                h = next((h for h in self.holes if math.dist(h.at, (x, y)) < .05), None)
                if not h:
                    self.add("FAIL", "BOARD-MISMATCH", "drill", f"board hole is not in the drill files at {fmt((x, y))}", ref or "via", None, pin)
                elif ref:
                    h.comp, h.pin = ref, pin
        if self.outline and self.bedge:
            xs, ys = [p[0] + shift[0] for p in self.bedge], [p[1] + shift[1] for p in self.bedge]
            if max(abs(a - b) for a, b in zip((min(xs), min(ys), max(xs), max(ys)), self.outline)) > .3:
                self.add("FAIL", "MISALIGNED", "outline", "outline does not sit where the KiCad board has it", comp="outline")

    def classify(self):
        extra = [o for k in ("mask", "paste") for s in SIDES for o in self.objs(f"{k}-{s}") if o.comp]
        for h in self.holes:
            on = [p for p in self.pads if p.shape.contains(*h.at)]
            for p in on:
                if p.kind == "any":
                    p.kind = "tht" if math.dist(p.at, h.at) < COINCIDE and max(p.shape.size) <= 3 * h.dia else "smd"
            tht = [p for p in on if p.kind == "tht"]
            inside_smd = any(p.kind == "smd" for p in on)
            h.pads = tht or [p for p in on if p.kind != "smd"] or on
            h.via = h.plated and (h.fn == "ViaDrill" or (not tht and any(p.kind == "via" for p in on))
                                  or (h.dia <= THERMAL_VIA and inside_smd))
            named = next((p for p in h.pads if p.comp), None) or next((o for o in extra if o.shape.contains(*h.at)), None)
            if not h.comp:
                h.comp, h.pin = (named.comp, named.pin) if named else (None, None)
            if h.plated and not on:
                self.add("FAIL", "HOLE-WITHOUT-PAD", "drill", f"plated hole with no copper pad at {fmt(h.at)}", h.comp or "?")
        for p in self.pads:
            if p.kind == "any":
                p.kind = "smd"
        drilled = {id(p) for h in self.holes for p in h.pads if not h.via}
        for p in self.pads:
            p.drilled = id(p) in drilled
            if p.kind == "tht" and not any(p.shape.contains(*h.at) for h in self.holes):
                self.add("FAIL", "PAD-WITHOUT-HOLE", {"drill", f"copper-{p.side}"}, f"through-hole pad has no hole at {fmt(p.at)}", p.comp or "?", None, p.pin)
        lost = [p for p in self.pads if not p.kind and not p.drilled] + [p for p in self.pads if p.kind in ("smd", "tht") and not p.comp]
        if lost:
            self.add("FAIL", "NOT-CHECKED", "copper-top", f"not checked: {len(lost)} pad(s) cannot be tied to a part, e.g. at {fmt(lost[0].at)}; "
                     "pass --board or export with X2 attributes", comp="pad-names")

    def status(self, comp, pin=None, fn=None):
        if comp and listed(self.hand, comp, pin):
            return "hand"
        if comp in self.unpop:
            return "empty"
        if comp in self.placed:
            return "fab"
        if comp is None or BARE.match(comp) or fn in ("TestPad", "FiducialPad") or BARE_LIB.search(self.bparts.get(comp, {}).get("lib", "")):
            return "bare"
        return "undeclared"

    # rules
    def check_lists(self):
        bom, cpl = self.bom or [], self.cpl or []
        bset, cset = set(bom), {c[0] for c in cpl}
        self.placed = bset | cset
        for what, names, other in (("BOM", bom, cset), ("CPL", [c[0] for c in cpl], bset)):
            row, notin = what.lower(), "CPL" if what == "BOM" else "BOM"
            for d in sorted(set(names)):
                if d not in other and self.bom is not None and self.cpl is not None:
                    self.add("FAIL", "BOM-CPL", {"bom", "cpl"}, f"in the {what} but not the {notin}", d)
                if d in self.hand:
                    self.add("FAIL", "HAND-IN-" + what, row, f"hand-soldered part is in the {what}; JLC will place it", d)
                if d in self.unpop:
                    self.add("FAIL", "UNPOPULATED-IN-" + what, row, f"unpopulated part is in the {what}; JLC will place it", d)
            for d, n in collections.Counter(names).items():
                if n > 1:
                    self.add("FAIL", "DUPLICATE-" + what, row, f"listed {n} times", d)
        comps = {p.comp for p in self.pads if p.comp} | {h.comp for h in self.holes if h.comp} | set(self.bparts)
        both = self.hand & self.unpop
        for d in sorted(both):
            self.add("FAIL", "BAD-LIST", "bom", "listed as both hand-soldered and unpopulated", d)
        if not comps:
            return
        for d in sorted(self.placed | {x if x in comps else x.split(".")[0] for x in self.hand | self.unpop}):
            if d not in comps:
                self.add("FAIL", "NOT-ON-BOARD", {"bom", "cpl"}, "listed, but no pad in the gerbers belongs to it", d)
        for d in sorted(c for c in comps if self.status(c) == "undeclared" and any(p.comp == c for p in self.pads)):
            if not all(self.status(d, p.pin) == "hand" for p in self.pads if p.comp == d):
                self.add("FAIL", "UNDECLARED", {"bom", "cpl"}, "has pads but is not in BOM/CPL, --hand or --unpopulated: who fits it?", d)

    def check_cpl(self):
        for d, _, _, side in self.cpl or ():
            if self.sides.get(d, side) != side:
                self.add("FAIL", "WRONG-SIDE", "cpl", f"CPL says {side}, --side says {self.sides[d]}", d)
            self.sides[d] = side
        for ref, part in self.bparts.items():
            if ref in self.placed and self.sides.get(ref, part["side"]) != part["side"]:
                self.add("FAIL", "WRONG-SIDE", "cpl", f"CPL says {self.sides[ref]}, the KiCad board says {part['side']}", ref)
            self.sides.setdefault(ref, part["side"])
        boxes = {}
        for p in self.pads:
            if p.comp and p.kind != "via":
                b = boxes.setdefault(p.comp, [1e9, 1e9, -1e9, -1e9, set()])
                b[0], b[1], b[2], b[3] = min(b[0], p.shape.box[0]), min(b[1], p.shape.box[1]), max(b[2], p.shape.box[2]), max(b[3], p.shape.box[3])
                if not p.drilled and p.kind == "smd":
                    b[4].add(p.side)
        rows = [(d, x, y, side, boxes[d]) for d, x, y, side in self.cpl or () if d in boxes]
        for d, x, y, side, b in rows:
            if len(b[4]) == 1 and side not in b[4]:
                self.add("FAIL", "WRONG-SIDE", "cpl", f"CPL says {side} but its SMT pads are on the other side", d)
        if not rows:
            return

        def fit(sign):
            d = [((b[0] + b[2]) / 2 - x, (b[1] + b[3]) / 2 - sign * y) for _, x, y, _, b in rows]
            m = tuple(statistics.median(v[i] for v in d) for i in (0, 1))
            return m, sum(math.dist(v, m) < .3 for v in d) / len(d)
        off, good = fit(1)
        if good < .5:
            if fit(-1)[1] >= .5:
                self.add("FAIL", "CPL-MIRRORED", "cpl", "CPL Y axis has the opposite sign to the gerbers")
            else:
                self.add("FAIL", "NOT-CHECKED", "cpl", "not checked: CPL positions do not match the gerber parts", comp="cpl-positions")
            return
        if math.hypot(*off) > .3:
            self.add("WARN", "CPL-ORIGIN", "cpl", f"CPL origin differs from the gerbers by {fmt(off)} mm; confirm in JLC's placement preview")
        else:
            off = (0, 0)
        for d, x, y, _, b in rows:
            x, y = x + off[0], y + off[1]
            if not (b[0] - .5 <= x <= b[2] + .5 and b[1] - .5 <= y <= b[3] + .5):
                self.add("WARN", "CPL-POSITION", "cpl", f"placement point {fmt((x, y))} is outside the part's own pads", d)

    def check_holes(self):
        for h in self.holes:
            if h.via:
                continue
            st = self.status(h.comp, h.pin, next((p.fn for p in h.pads), None))
            own, cells = self.sides.get(h.comp), {}
            for side in SIDES:
                pads = [p for p in h.pads if p.side == side]
                over = self.paste[side].touches(h.shape)
                ring = any(self.paste[side].coverage(p.shape) > .01 for p in pads) if h.plated else False
                cells["paste " + side] = "over hole" if over else "on pad" if ring else "-"
                opened = any(self.mask[side].coverage(p.shape) >= .05 for p in pads) or self.mask[side].touches(h.shape)
                cells["mask " + side] = "open" if opened else "closed"
                row = f"paste-{side}"
                name = h.comp or "unnamed"
                if (over or ring) and not (h.comp and listed(self.allow_paste, h.comp, h.pin)):
                    ref = (name, side, h.pin or fmt(h.at), h.at)
                    if not h.plated:
                        self.add("FAIL", "PASTE-ON-UNPLATED-HOLE", row, "paste opening over an unplated hole", *ref)
                    elif st != "fab":
                        what = {"hand": "hand-soldered", "empty": "unpopulated", "bare": "bare or mounting", "undeclared": "undeclared part's"}[st]
                        self.add("FAIL", "PASTE-ON-HAND-HOLE" if st == "hand" else "PASTE-ON-EMPTY-HOLE", row, f"paste opening over a {what} hole", *ref)
                    elif own is None:
                        self.add("FAIL", "NOT-CHECKED", row, "not checked: part's side is unknown; pass --side REF=top|bottom", *ref)
                    elif side != own:
                        self.add("FAIL", "PASTE-OPPOSITE-SIDE", row, f"paste over a plated component hole on the side opposite the part ({own})", *ref)
                    else:
                        self.add("WARN", "PASTE-IN-HOLE", row, "paste over a through-hole tab on the part's own side: state who solders it and how", *ref)
                if h.plated and pads and not opened and st in ("fab", "hand"):
                    self.add("FAIL", "NO-MASK-OPENING", f"mask-{side}", "pad to be soldered has no solder-mask opening", name, side, h.pin, h.at)
            pasted = own and cells["paste " + own] != "-"
            who = ("nobody (unplated)" if not h.plated else {
                "hand": "user, by hand", "empty": "nobody (unpopulated)", "bare": "nobody", "undeclared": "NOT DECLARED",
                "fab": "JLC, paste-in-hole reflow" if pasted else "JLC, hand/wave: confirm it is quoted"}[st])
            pad = next((p.shape.size for p in h.pads), None)
            self.table.append({"designator": h.comp or "?", "pin": h.pin or "-", "at": fmt(h.at), "pad": f"{pad[0]:.2f}x{pad[1]:.2f}" if pad else "none",
                               "drill": h.text + ("" if h.plated else " NPTH"), **cells, "who solders": who})
        self.table.sort(key=lambda r: ([int(t) if t.isdigit() else t for t in re.split(r"(\d+)", f"{r['designator']} {r['pin']}")], r["at"]))

    def check_smt(self):
        by_comp = collections.defaultdict(list)
        for p in self.pads:
            if p.kind == "smd" and not p.drilled and p.comp:
                by_comp[p.comp].append(p)
        vias = [h for h in self.holes if h.via]
        for comp, pads in by_comp.items():
            exposed = [p for p in pads if self.exposed(p, pads)]
            if len(exposed) >= 4:   # pad already split into a grid
                exposed = []
            for p in pads:
                st, side = self.status(comp, p.pin, p.fn), p.side
                cov, mask = self.paste[side].coverage(p.shape), self.mask[side].coverage(p.shape)
                ref = (comp, side, p.pin, p.at)
                row = f"paste-{side}"
                allowed = listed(self.allow_paste, comp, p.pin)
                if st in ("bare", "empty") and cov > .01 and not allowed:
                    self.add("FAIL", "PASTE-ON-BARE-PAD", row, "paste on a test pad, fiducial, jumper or unpopulated part (--allow-paste if intended)", *ref)
                elif st == "hand":
                    if cov > .01 and not allowed:
                        self.add("WARN", "PASTE-ON-HAND-SMT", row, "paste on an SMT pad the user will hand solder", *ref)
                    if mask < .05:
                        self.add("FAIL", "NO-MASK-OPENING", f"mask-{side}", "pad to be soldered has no solder-mask opening", *ref)
                elif st == "fab":
                    if self.sides.get(comp, side) != side:
                        if cov > .01 and not allowed:
                            self.add("WARN", "PASTE-OPPOSITE-SMT", row, "paste on an SMT pad on the side opposite the part", *ref)
                        continue
                    if listed(self.allow_no_paste, comp, p.pin):
                        continue
                    if mask < .05:
                        self.add("FAIL", "NO-MASK-OPENING", f"mask-{side}", "pad to be soldered has no solder-mask opening", *ref)
                    if cov < .05:
                        self.add("FAIL", "NO-PASTE", row, "SMT pad of a populated part has no paste (--allow-no-paste if intended)", *ref)
                    elif cov < .2:
                        self.add("WARN", "LOW-PASTE", row, f"paste covers only {cov:.0%} of the pad", *ref)
                    if p in exposed and any(
                            o.dark and sum(o.shape.contains(*s) for s in p.shape.samples()) >= .8 * len(p.shape.samples()) for o in self.paste[side].near(p.shape)):
                        self.add("WARN", "FULL-PASTE-EP", row, "exposed pad has one full-size paste opening; window it or accept the risk of floating and voids", *ref)
        for side in SIDES:
            for h in vias:
                if self.paste[side].touches(h.shape):
                    p = next((p for p in self.pads if p.side == side and p.kind == "smd" and p.shape.contains(*h.at)), None)
                    self.add("WARN", "VIA-IN-PASTE", f"paste-{side}", "via inside a paste opening; solder can drain unless it is filled and capped",
                             p.comp if p else "via", side, p.pin if p else fmt(h.at), h.at)
            shapes = Image([Obj("", p.shape, True, p.at, [], None, None, None) for p in self.pads if p.side == side]
                           + [Obj("", h.shape, True, h.at, [], None, None, None) for h in self.holes])
            for o in self.objs(f"paste-{side}"):
                if o.dark and not shapes.coverage(o.shape):
                    self.add("WARN", "PASTE-WITHOUT-PAD", f"paste-{side}", "paste opening on no identified pad", o.comp or "unnamed", side, fmt(o.at), o.at)

    @staticmethod
    def exposed(p, pads):
        p.shape.samples()
        if p.fn == "HeatsinkPad":
            return p.shape.area >= 1
        rest = [q for q in pads if q is not p]
        if len(rest) < 3 or p.shape.area < 1:
            return False
        for q in rest:
            q.shape.samples()
        xs, ys = [q.at[0] for q in rest], [q.at[1] for q in rest]
        return (p.shape.area >= 2 * statistics.median(q.shape.area for q in rest)
                and min(xs) < p.at[0] < max(xs) and min(ys) - .01 <= p.at[1] <= max(ys) + .01)

    def run(self):
        self.check_layers()
        self.guard("outline", self.check_outline)
        self.guard("copper-top", self.find_pads)
        core = ["copper-top", "copper-bottom", "mask-top", "mask-bottom", "paste-top", "paste-bottom"]
        broken = [r for r in core if r not in self.allow_missing and not self.files.get(r, (0, None))[1]]
        drills_bad = any(f["id"] == f"NOT-CHECKED:{n}" for f in self.fails for n in getattr(self, "drill_files", []))
        self.placed = set()
        if broken or drills_bad or not getattr(self, "drill_files", None) or self.bom is None or self.cpl is None:
            self.guard("bom", self.check_lists)
            self.add("FAIL", "NOT-CHECKED", core + ["drill"], "not checked: pad, paste and mask rules did not run because an input is missing or unreadable", comp="pads")
            return
        self.paste = {s: Image(self.objs(f"paste-{s}")) for s in SIDES}
        self.mask = {s: Image(self.objs(f"mask-{s}")) for s in SIDES}
        for row, step in (("drill", self.check_alignment), ("copper-top", self.match_board), ("drill", self.classify), ("bom", self.check_lists),
                          ("cpl", self.check_cpl), ("drill", self.check_holes), ("paste-top", self.check_smt)):
            self.guard(row, step)
        self.complete = True

    # output
    def release(self):
        note = {
            "copper": ("present, parses, inside outline, pads match holes", "clearances, shorts, connectivity (run DRC)"),
            "copper-inner": ("present, parses, inside outline, pads match drills", "plane shapes, clearances (run DRC)"),
            "mask": ("aligned to copper; every soldered pad is open", "slivers and dams between pads"),
            "paste": ("aligned; every pad, hole and side checked against who solders it", "stencil thickness, paste volume"),
            "silk": ("present, parses, over the board", "text, polarity marks, overlap with pads"),
            "outline": ("present, parses, contains all pads and holes" + ("; matches KiCad board" if self.has_board else ""),
                        "closed contour, cut-outs, size against the enclosure"),
        }
        rows = [(r, *note[re.sub(r"\d+$", "", r) if "inner" in r else r.split("-")[0]]) for r in self.required]
        rows += [("drill", "parses, plating known, aligned to pads", "finished-hole fit to real part leads"),
                 ("bom", "designators match CPL, gerbers and hand-solder list", "part numbers, values, stock (parts.py bom-check)"),
                 ("cpl", "designators, side, origin, position on own pads", "rotation and pin 1 (JLC placement preview)")]
        out = []
        for row, what, notdone in rows:
            hit = [f for f in self.findings if row in f["rows"]]
            how = "fab_audit.py"
            if any(f["level"] == "FAIL" for f in hit):
                res = "FAIL"
            elif row in self.allow_missing and row not in self.files:
                res = "UNCHECKED: absent by choice" if not self.looked.get(row) else "ABSENT: " + self.looked[row]
            elif any(f in self.undecided for f in hit):
                res = "UNCHECKED: WARN undecided"
            elif row.split("-")[0] in ("paste", "silk"):
                res = "PASS" if self.looked.get(row) else "UNCHECKED: look at the image"
                how += " + image" + (f" ({self.looked[row]})" if self.looked.get(row) else "")
            else:
                res = "PASS"
            out.append({"output": row, "what was checked": what, "how": how, "result": res, "NOT checked": notdone})
        return out

    @property
    def releasable(self):
        return self.complete and not self.fails and not self.undecided and all(r["result"].startswith(("PASS", "ABSENT")) for r in self.release())

    def report(self):
        out = [f"{k} sha256 {v}" for k, v in self.sha.items()]
        out += ["ignored in zip: " + ", ".join(self.ignored)] if self.ignored else []
        out += ["", "## Through-hole pads", ""] + (markdown(self.table) if self.table else ["none found" if self.complete else "NOT CHECKED"])
        out += ["", "## Findings", ""]
        for f in self.findings:
            pins = f" (pads {', '.join(map(str, f['pins'][:12]))}{' and more' if len(f['pins']) > 12 else ''})" if f["pins"] else ""
            out.append(f"{f['level']} {f['id']}: {f['text']}{pins}")
            if f["level"] == "WARN":
                out.append(f"     decision: {self.decisions.get(f['id'], 'NONE - needs a written decision')}")
        out += ["none"] if not self.findings else []
        out += ["", "## Release table", ""] + markdown(self.release()) + [""]
        out += [self.decision_note] if self.decision_note else []
        if self.fails:
            verdict = f"FAIL: {len(self.fails)} failure(s), {len(self.warns)} warning(s). Do not upload."
        elif self.releasable:
            verdict = "PASS: every row checked, every warning decided. Any change to these files voids this."
        else:
            verdict = f"NO FAILURES, NOT RELEASED: {len(self.undecided)} warning(s) undecided; see UNCHECKED rows above."
        return "\n".join(out + [verdict])

    def template(self):
        look = [r["output"] for r in self.release() if r["output"].split("-")[0] in ("paste", "silk") or r["result"].startswith(("UNCHECKED: absent", "ABSENT"))]
        return {"sha256": self.sha, "decisions": {f["id"]: self.decisions.get(f["id"], "") for f in self.warns},
                "looked": {r: self.looked.get(r, "") for r in look}}

    def render(self, folder):
        """PNG per side for paste and silk. Bottom images are mirrored, as seen from the back."""
        if not self.outline or not self.complete:
            return []
        b = [self.outline[0] - 2, self.outline[1] - 2, self.outline[2] + 2, self.outline[3] + 2]
        s = min(24.0, 2400 / max(b[2] - b[0], b[3] - b[1]))
        w, h = int((b[2] - b[0]) * s) + 1, int((b[3] - b[1]) * s) + 1
        os.makedirs(folder, exist_ok=True)

        def bitmap(items):
            buf = bytearray(w * h)
            for dark, shape in items:
                y0, y1 = max(0, int((b[3] - shape.box[3]) * s)), min(h - 1, int((b[3] - shape.box[1]) * s) + 1)
                for py in range(y0, y1 + 1):
                    y, spans = b[3] - (py + .5) / s, bytearray(w)
                    for on, ring in shape.prims:
                        xs, (ax, ay) = [], ring[-1]
                        for bx, by in ring:
                            if (ay > y) != (by > y):
                                xs.append((bx - ax) * (y - ay) / (by - ay) + ax)
                            ax, ay = bx, by
                        xs.sort()
                        for l, r in zip(xs[::2], xs[1::2]):
                            l, r = max(0, math.ceil((l - b[0]) * s - .5)), min(w, math.ceil((r - b[0]) * s - .5))
                            if r > l:
                                spans[l:r] = (b"\1" if on else b"\0") * (r - l)
                    i = py * w
                    for m in re.finditer(b"\1+", bytes(spans)):
                        buf[i + m.start():i + m.end()] = (b"\1" if dark else b"\0") * (m.end() - m.start())
            return buf

        edge = bitmap([(1, Shape([(1, capsule(p, q, .08))])) for o in self.objs("outline") for p, q in zip(o.path, o.path[1:])])
        holes = bitmap([(1, x.shape) for x in self.holes])
        written = []
        for side in SIDES:
            pads = bitmap([(1, p.shape) for p in self.pads if p.side == side])
            mask = bitmap([(o.dark, o.shape) for o in self.objs(f"mask-{side}")])
            ring = bitmap([(1, Shape([(1, circle(*at, 1.6)), (0, circle(*at, 1.4))])) for sd, at in self.marks if sd in (side, None)])
            for kind, colour in (("paste", (215, 40, 40)), ("silk", (20, 20, 20))):
                top = bitmap([(o.dark, o.shape) for o in self.objs(f"{kind}-{side}")])
                order = [(ring, (255, 0, 220)), (edge, (0, 0, 0))]
                order += [(top, colour), (holes, (40, 90, 230))] if kind == "silk" else [(holes, (40, 90, 230)), (top, colour)]
                order += [(pads, (225, 170, 60)), (mask, (190, 225, 190))]
                px = bytearray(b"\xf4" * (w * h * 3))
                for layer, rgb in reversed(order):
                    for m in re.finditer(b"\1+", bytes(layer)):
                        px[m.start() * 3:m.end() * 3] = bytes(rgb) * (m.end() - m.start())
                if kind == "paste":     # paste over a hole is what matters: dark red
                    both = (int.from_bytes(holes, "big") & int.from_bytes(top, "big")).to_bytes(w * h, "big")
                    for m in re.finditer(b"\1+", both):
                        px[m.start() * 3:m.end() * 3] = bytes((90, 0, 0)) * (m.end() - m.start())
                raw = bytearray()
                for y in range(h):
                    line = px[y * w * 3:(y + 1) * w * 3]
                    if side == "bottom":
                        line[0::3], line[1::3], line[2::3] = line[0::3][::-1], line[1::3][::-1], line[2::3][::-1]
                    raw += b"\0" + line
                chunk = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
                path = os.path.join(folder, f"{kind}-{side}.png")
                with open(path, "wb") as f:
                    f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))
                written.append(path)
        return written


def fmt(p):
    return f"({p[0]:.2f}, {p[1]:.2f})"


def markdown(rows):
    cols = list(rows[0])
    wide = [max(len(c), *(len(str(r[c])) for r in rows)) for c in cols]
    line = lambda cells: "| " + " | ".join(str(c).ljust(w) for c, w in zip(cells, wide)) + " |"
    return [line(cols), "|" + "|".join("-" * (w + 2) for w in wide) + "|"] + [line(r[c] for c in cols) for r in rows]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    names = lambda s: [] if s.strip().lower() == "none" else [x for x in re.split(r"[,\s]+", s) if x]
    ap.add_argument("zip")
    ap.add_argument("--bom", required=True)
    ap.add_argument("--cpl", required=True)
    ap.add_argument("--hand", type=names, required=True, help="parts or pads the user solders, or 'none'")
    ap.add_argument("--unpopulated", type=names, default=[], help="parts left empty")
    ap.add_argument("--board", help=".kicad_pcb, to name pads and cross-check the export")
    ap.add_argument("--side", action="append", default=[], metavar="REF=top|bottom", help="side of a part that is not in the CPL")
    ap.add_argument("--allow-paste", type=names, default=[], help="bare or empty pads meant to have paste")
    ap.add_argument("--allow-no-paste", type=names, default=[], help="SMT pads meant to have no paste, e.g. SHT40 die pad")
    ap.add_argument("--allow-missing", type=names, default=[], help="layers left out on purpose, e.g. silk-bottom")
    ap.add_argument("--ignore", action="append", default=[], metavar="REGEX", help="zip members to skip")
    ap.add_argument("--layers", type=int, help="copper layer count, if the files do not state it")
    ap.add_argument("--decisions", help="JSON of written decisions; created as a template if absent")
    ap.add_argument("--render", metavar="DIR", help="write paste and silk PNGs for both sides")
    a = ap.parse_args(argv)
    sides = dict(s.split("=", 1) for s in a.side if "=" in s)
    if len(sides) != len(a.side) or any(v not in SIDES for v in sides.values()):
        ap.error("--side takes REF=top or REF=bottom")
    try:
        audit = Audit(a.zip, a.bom, a.cpl, a.hand, a.unpopulated, a.board, sides, a.allow_paste, a.allow_no_paste,
                      a.allow_missing, a.ignore, a.layers, a.decisions)
    except (OSError, json.JSONDecodeError) as e:
        sys.exit(f"error: {e}")
    print(audit.report())
    if a.render:
        print("images:", ", ".join(audit.render(a.render)) or "NOT WRITTEN: files could not be read")
    if a.decisions and not os.path.exists(a.decisions):
        with open(a.decisions, "w") as f:
            json.dump(audit.template(), f, indent=2)
        print("decision template:", a.decisions)
    return 1 if audit.fails else 0


if __name__ == "__main__":
    sys.exit(main())
