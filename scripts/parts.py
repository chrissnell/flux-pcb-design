#!/usr/bin/env python3
"""JLCPCB / LCSC part lookup: stock, Basic/Extended, price, package, datasheets, BOM audit.

Stdlib only. Data comes from JLCPCB's assembly-parts search (authoritative for
what JLC can place) and LCSC's product-detail API (parametrics, datasheet PDF).

  parts.py lookup C8678 C2913202 [--json]
  parts.py search "22uH 6045" [--basic] [--min-stock 5000] [--limit 15]
  parts.py bom-check subsystems/*/bom.md [--boards 5] [--attrition 1.2]
  parts.py datasheet C2913202 [--dir datasheets] [--grep "Pin"]
"""
import argparse
import csv
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

UA = "Mozilla/5.0 (compatible; parts-lookup/0.1)"
JLC_SEARCH = "https://jlcpcb.com/api/overseas-pcb-order/v1/shoppingCart/smtGood/selectSmtComponentList"
LCSC_DETAIL = "https://wmsc.lcsc.com/ftps/wm/product/detail?productCode={}"
CODE_RE = re.compile(r"\bC\d{3,9}\b")


def _http(url, body=None, timeout=20, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": UA}
    if data:
        headers["Content-Type"] = "application/json"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                payload = r.read()
                return payload if raw else json.loads(payload)
        except Exception as e:  # network blips are common; back off and retry
            last = e
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"request failed: {url}: {last}")


def jlc_search(keyword, size=50):
    d = _http(JLC_SEARCH, {"keyword": keyword, "currentPage": 1, "pageSize": size})
    info = (d.get("data") or {}).get("componentPageInfo") or {}
    return info.get("list") or [], info.get("total") or 0


def lcsc_detail(code):
    try:
        return (_http(LCSC_DETAIL.format(code)) or {}).get("result") or {}
    except RuntimeError:
        return {}


def price_at(tiers, qty):
    for t in sorted(tiers or [], key=lambda t: t["startNumber"]):
        end = t["endNumber"]
        if qty >= t["startNumber"] and (end == -1 or qty <= end):
            return float(t["productPrice"])
    return float(tiers[0]["productPrice"]) if tiers else None


def lib_type(c):
    t = {"base": "Basic", "expand": "Extended"}.get(c.get("componentLibraryType"), c.get("componentLibraryType"))
    return "Basic(pref)" if c.get("preferredComponentFlag") and t == "Extended" else t


def normalize(c):
    tiers = c.get("componentPrices") or []
    return {
        "lcsc": c.get("componentCode"),
        "mpn": c.get("componentModelEn"),
        "brand": c.get("componentBrandEn"),
        "package": c.get("componentSpecificationEn"),
        "library": lib_type(c),
        "stock": c.get("stockCount"),
        "p1": price_at(tiers, 1),
        "p10": price_at(tiers, 10),
        "p100": price_at(tiers, 100),
        "category": c.get("componentTypeEn"),
        "description": c.get("describe"),
        "attributes": {a["attribute_name_en"]: a["attribute_value_name"] for a in c.get("attributes") or []},
        "datasheet": c.get("dataManualUrl"),
        "url": f"https://jlcpcb.com/partdetail/{c.get('urlSuffix')}" if c.get("urlSuffix") else None,
    }


def lookup(code):
    rows, _ = jlc_search(code, size=5)
    for c in rows:
        if c.get("componentCode") == code:
            return normalize(c)
    # Not in JLC's assembly library; fall back to LCSC catalog.
    r = lcsc_detail(code)
    if not r:
        return None
    return {
        "lcsc": code, "mpn": r.get("productModel"), "brand": r.get("brandNameEn"),
        "package": r.get("encapStandard"), "library": "NOT-IN-JLC-ASSEMBLY",
        "stock": r.get("stockNumber"), "p1": None, "p10": None, "p100": None,
        "category": r.get("catalogName"), "description": r.get("productNameEn"),
        "attributes": {p["paramNameEn"]: p["paramValueEn"] for p in r.get("paramVOList") or []},
        "datasheet": r.get("pdfUrl"), "url": None,
    }


def fmt_row(p):
    money = lambda v: f"${v:.4f}" if v is not None else "-"
    return (f"{p['lcsc']:<10} {p['library']:<12} stock={p['stock']!s:<9} "
            f"{money(p['p1'])}/{money(p['p10'])}/{money(p['p100'])}  "
            f"{p['mpn']} [{p['package']}] — {p['description']}")


# ---- value / package matching for BOM audit --------------------------------

MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
VAL_RE = re.compile(r"(\d+(?:\.\d+)?)\s*([pnuµmkKMG]?)\s*(Ω|ohm|R|F|H)(?![a-zA-Z])|(\d+)([RKkM])(\d+)")
PKG_RE = re.compile(r"\b(0201|0402|0603|0805|1206|1210|1812|2010|2512|SOT-?23(?:-\d)?|SOD-?\d+\w*|SMA|SMB|SMC|SOIC-?\d+|SOT-?\d+|SC-?\d+\w*|QFN-?\d+|TSSOP-?\d+|DO-?214A[ABC])\b", re.I)


def parse_values(text):
    """Return set of (unit, value) like ('Ω', 1000.0) found in text. Handles 4k7 / 2R2 notation."""
    out = set()
    for m in VAL_RE.finditer(text or ""):
        if m.group(1):
            num, mult, unit = float(m.group(1)), m.group(2), m.group(3)
            unit = "Ω" if unit in ("ohm", "R") else unit
            out.add((unit, round(num * MULT[mult], 15)))
        else:
            a, sep, b = m.groups()[3:]
            mult = {"R": 1.0, "K": 1e3, "k": 1e3, "M": 1e6}[sep]
            out.add(("Ω", round(float(f"{a}.{b}") * mult, 15)))
    return out


def norm_pkg(s):
    return re.sub(r"[-\s]", "", (s or "").upper())


# Names LCSC/JLC and datasheets use interchangeably for the same footprint.
PKG_ALIASES = [
    {"SOT363", "SC88", "SC706", "TSSOP6", "US6"},
    {"SOT235", "SOT25", "SC74A", "SOT753"},
    {"SOT236", "SOT26", "SC74"},
    {"SOT323", "SC70", "SC703"},
    {"SOD323", "SC76"},
    {"SMA", "DO214AC"},
    {"SMB", "DO214AA"},
    {"SMC", "DO214AB"},
]


def pkg_variants(p):
    for group in PKG_ALIASES:
        if p in group:
            return group
    return {p}


def read_bom_rows(path):
    """Parse a markdown table or CSV into dicts. Any row holding an LCSC code counts."""
    text = open(path, encoding="utf-8", errors="replace").read()
    rows = []
    if path.lower().endswith(".csv"):
        for r in csv.DictReader(io.StringIO(text)):
            rows.append({k.strip(): (v or "").strip() for k, v in r.items() if k})
        return rows
    header = None
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        if header is None:
            header = cells
            continue
        rows.append(dict(zip(header, cells)))
    return rows


def pick(row, *names):
    for k, v in row.items():
        if any(n in k.lower() for n in names):
            return v
    return ""


def bom_check(paths, boards, attrition, as_json):
    findings, seen = [], {}
    for path in paths:
        for row in read_bom_rows(path):
            codes = CODE_RE.findall(" ".join(row.values()))
            if not codes:
                continue
            code = codes[0]
            ref = pick(row, "ref", "designator") or "?"
            qty_txt = pick(row, "qty", "quantity")
            qty = int(re.sub(r"\D", "", qty_txt) or len(re.split(r"[,\s]+", ref.strip())) or 1)
            if code not in seen:
                seen[code] = lookup(code)
            p = seen[code]
            issues = []
            if p is None:
                issues.append("NOT FOUND")
            else:
                need = int(qty * boards * attrition) + 5
                if not p["stock"]:
                    issues.append("OUT OF STOCK")
                elif p["stock"] < need:
                    issues.append(f"LOW STOCK {p['stock']} < need {need}")
                elif p["stock"] < 20 * need:
                    issues.append(f"thin stock {p['stock']} (<20x need)")
                if p["library"] == "NOT-IN-JLC-ASSEMBLY":
                    issues.append("not in JLC assembly library")
                row_text = " ".join(v for k, v in row.items() if "lcsc" not in k.lower())
                catalog = f"{p['description']} {p['mpn']} {' '.join(map(str, p['attributes'].values()))}"
                want_vals, have_vals = parse_values(row_text), parse_values(catalog)
                for unit, val in want_vals:
                    same_unit = {v for u, v in have_vals if u == unit}
                    if same_unit and not any(abs(v - val) <= 1e-9 * max(val, 1e-12) + 1e-15 for v in same_unit):
                        issues.append(f"VALUE MISMATCH want {val:g}{unit}, catalog has {sorted(same_unit)}")
                want_pkgs = {norm_pkg(m) for m in PKG_RE.findall(row_text)}
                have_pkg = norm_pkg(f"{p['package']} {p['description']}")
                if want_pkgs and not any(v in have_pkg for w in want_pkgs for v in pkg_variants(w)):
                    issues.append(f"PACKAGE MISMATCH want {'/'.join(sorted(want_pkgs))}, catalog {p['package']}")
            findings.append({"file": path, "ref": ref, "lcsc": code, "qty": qty, "part": p, "issues": issues})
    if as_json:
        print(json.dumps(findings, indent=1, ensure_ascii=False))
    else:
        bad = [f for f in findings if any(not i.startswith("thin") for i in f["issues"])]
        warn = [f for f in findings if f["issues"] and f not in bad]
        for f in bad + warn:
            tag = "FAIL" if f in bad else "warn"
            desc = f["part"]["description"] if f["part"] else ""
            print(f"[{tag}] {f['ref']} {f['lcsc']} ({os.path.basename(f['file'])}): {'; '.join(f['issues'])}\n        {desc}")
        ext = sorted({f["lcsc"] for f in findings if f["part"] and f["part"]["library"] == "Extended"})
        print(f"\n{len(findings)} rows, {len(seen)} unique parts, {len(bad)} FAIL, {len(warn)} warn, "
              f"{len(ext)} Extended parts (JLC loading fee each): {' '.join(ext)}")
    return 1 if any(any(not i.startswith("thin") for i in f["issues"]) for f in findings) else 0


# ---- search ----------------------------------------------------------------

def search(keyword, basic_only, min_stock, limit, as_json):
    rows, total = jlc_search(keyword, size=100)
    tokens = [t.lower() for t in keyword.split()]
    parts = []
    for c in rows:
        p = normalize(c)
        hay = f"{p['description']} {p['mpn']} {p['package']} {' '.join(p['attributes'].values())}".lower()
        p["match"] = sum(t in hay for t in tokens) / max(len(tokens), 1)
        if basic_only and not p["library"].startswith("Basic"):
            continue
        if (p["stock"] or 0) < min_stock:
            continue
        parts.append(p)
    rank = {"Basic": 0, "Basic(pref)": 1, "Extended": 2}
    parts.sort(key=lambda p: (-p["match"], rank.get(p["library"], 3), -(p["stock"] or 0)))
    parts = parts[:limit]
    if as_json:
        print(json.dumps(parts, indent=1, ensure_ascii=False))
    else:
        print(f"# {total} JLC hits for {keyword!r}; showing {len(parts)} (ranked: keyword match, Basic, stock)")
        for p in parts:
            print(fmt_row(p))


# ---- datasheet -------------------------------------------------------------

def datasheet(code, outdir, pattern, context):
    os.makedirs(outdir, exist_ok=True)
    pdf = os.path.join(outdir, f"{code}.pdf")
    txt = os.path.join(outdir, f"{code}.txt")
    if not os.path.exists(pdf):
        p = lookup(code)
        urls = [u for u in [(p or {}).get("datasheet"), lcsc_detail(code).get("pdfUrl")] if u]
        for u in urls:
            try:
                blob = _http(u, raw=True, timeout=60)
            except RuntimeError:
                continue
            if blob[:4] == b"%PDF":
                open(pdf, "wb").write(blob)
                break
        else:
            sys.exit(f"{code}: no downloadable PDF datasheet (tried {len(urls)} URLs)")
    if not os.path.exists(txt):
        try:
            subprocess.run(["pdftotext", "-layout", pdf, txt], check=True)
        except FileNotFoundError:
            sys.exit(f"saved {pdf}; install poppler (pdftotext) for text extraction")
    print(f"pdf: {pdf}\ntxt: {txt}")
    if pattern:
        lines = open(txt, encoding="utf-8", errors="replace").read().splitlines()
        rx = re.compile(pattern, re.I)
        for i, line in enumerate(lines):
            if rx.search(line):
                lo, hi = max(0, i - context), min(len(lines), i + context + 1)
                print(f"--- line {i + 1}")
                print("\n".join(lines[lo:hi]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("lookup"); a.add_argument("codes", nargs="+"); a.add_argument("--json", action="store_true")
    s = sub.add_parser("search"); s.add_argument("keyword"); s.add_argument("--basic", action="store_true")
    s.add_argument("--min-stock", type=int, default=0); s.add_argument("--limit", type=int, default=15)
    s.add_argument("--json", action="store_true")
    b = sub.add_parser("bom-check"); b.add_argument("files", nargs="+"); b.add_argument("--boards", type=int, default=5)
    b.add_argument("--attrition", type=float, default=1.2); b.add_argument("--json", action="store_true")
    d = sub.add_parser("datasheet"); d.add_argument("code"); d.add_argument("--dir", default="datasheets")
    d.add_argument("--grep"); d.add_argument("--context", type=int, default=3)
    args = ap.parse_args()

    if args.cmd == "lookup":
        found = {c: lookup(c) for c in args.codes}
        if args.json:
            print(json.dumps(found, indent=1, ensure_ascii=False))
        else:
            for c, p in found.items():
                print(fmt_row(p) if p else f"{c:<10} NOT FOUND")
                if p and p["datasheet"]:
                    print(f"{'':<10} datasheet: {p['datasheet']}")
    elif args.cmd == "search":
        search(args.keyword, args.basic, args.min_stock, args.limit, args.json)
    elif args.cmd == "bom-check":
        sys.exit(bom_check(args.files, args.boards, args.attrition, args.json))
    elif args.cmd == "datasheet":
        datasheet(args.code, args.dir, args.grep, args.context)


if __name__ == "__main__":
    main()
