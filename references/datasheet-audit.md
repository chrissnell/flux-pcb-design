# Stage 3: Datasheet audit and stock gate (before any Flux dispatch)

This is the single most valuable step in the methodology. On the reference project it found HIGH-severity errors in 5 of 7 subsystems after every gate had been approved: ESP32-S3-WROOM-1 pins 36↔37 and 38↔39 mirrored (a radio enable landed on the boot-log TX pin), SHT40 specified as 5 pins with an invented ADDR pin, WS2812B pinout entirely wrong, TVS array ground on the wrong pin, regulator package variants with different pin maps, a charger divider that would have overcharged the battery. Each error that reached Flux instead cost a pause-and-fix round (≈1–5 ACU) — or would have been a dead board.

## When

- Once across all subsystems after integration (stage 3), before the first schematic dispatch.
- Again per subsystem at dispatch time, for anything amended since.
- Any time a part is swapped mid-dispatch — a mid-dispatch fix on the reference project introduced a code that was a different part entirely (C8486 is a 1SS357, not a Zener).

## How

Spawn one **read-only** subagent per subsystem in parallel, then fix in the main session (or one fixer agent per subsystem). Prompt skeleton for each auditor:

```
Audit subsystems/<slug>/ of a PCB design for errors before it is sent to a paid schematic tool.
READ ONLY — do not edit files.

Read README.md, pinout.md, reference-design.md, bom.md, flux-prompt.md.
For every IC, module, transistor, diode array and multi-pad connector:
1. Identify the exact MPN and package suffix (same die, different package = different pin map).
2. Get the manufacturer datasheet as text:
     python3 <skill>/scripts/parts.py datasheet <LCSC code> --dir datasheets --grep "<pin|Pin Configuration|Pin Functions>"
   or WebFetch the manufacturer PDF; if the summary is unreadable, run pdftotext -layout on the raw
   PDF the harness saved under tool-results. If you still cannot read it, mark the part UNVERIFIED.
   Never use memory, hobby sites or forum posts.
3. QUOTE the datasheet's pin table rows verbatim (with table/figure number and page), then compare
   pin# ↔ name ↔ net against pinout.md AND flux-prompt.md. "Matches" without a quote is not accepted.
4. Recompute every divider/setpoint (regulator FB, charger float/MPPT, current limits, LED currents,
   ADC dividers) from the specified resistor values and compare with the stated target.
5. Flag the same net name on both sides of a series/sense element (shunts, series R, ferrites).
6. Flag passives outside the datasheet's recommended range and deviations from the reference circuit.
7. Run: python3 <skill>/scripts/parts.py bom-check subsystems/<slug>/bom.md --boards <N>
8. Check that every LCSC code's catalog description matches the intended part (value, package, type).

Output (< 400 words):
- ICs audited: list with VERIFIED (quoted) / ISSUE / UNVERIFIED
- Findings table: Severity (HIGH/MED/LOW) | Ref | Part | Issue | Datasheet ref (page/table)
- Clean items
Do not invent problems; if unsure, say so.
```

Give a second, independent check (another source or another agent) to small parts with commonly confused pinouts: single-gate logic (SOT-23-5/SC-70), SOT-23 BJTs/FETs (JEDEC vs Chinese pin labels), TVS/ESD arrays, multi-pad switches, LEDs with integrated drivers. The one pinout error that slipped past the reference project's audit was an SN74LVC1G17 the auditor claimed matched.

## Fixing

Edit files in place (flux-prompt, pinout, reference-design, bom, candidates), propagate per the amendment rule, and add to each validation.md:

```markdown
## Pre-Flux datasheet audit — YYYY-MM-DD
| Severity | Ref | Was | Now | Source (datasheet, table, page) |
Unverified parts: …
```

## Stock gate

Run `parts.py bom-check subsystems/*/bom.md --boards <N>` (or on `integration/full-bom.md`):
- **Before the first schematic dispatch** — record stock and date in the BOMs.
- **Again right before the layout dispatch** — footprints lock at layout; a 1210 → 0805 change after that is a respin.
- **Again right before ordering.**

Every FAIL gets fixed (in the design files, propagated); every "thin stock" warning gets a pre-approved alternate written into the BOM's substitution envelope. Report the Extended-part count and list "Standard Only" parts (decides the PCBA tier).
