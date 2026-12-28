# Stage 8: Export and JLCPCB order

Ordering took ~12 hours on the reference project, mostly BOM rework. With real LCSC codes in the schematic and `bom-check` before export, it should be a short checklist.

## Export from Flux
Ask Flux explicitly (≈4 ACU): Gerbers with JLC layer naming, PTH + NPTH Excellon, BOM CSV (`Comment, Designator, Footprint, LCSC Part #`), CPL CSV (`Designator, Mid X, Mid Y, Layer, Rotation`). Flux returns signed `flux.ai/fx/…` URLs **in the thread message** (not project Files), and they expire within minutes: `curl -L -o` them immediately into `fab/`, check non-zero sizes; if they've expired, ask the user to download from the Flux UI.

## Before upload
1. `parts.py bom-check fab/BOM.csv --boards <N>` → zero FAIL. Any blank LCSC cell gets a **looked-up** code, never a remembered one.
2. Parts the user will hand-solder or doesn't want placed: remove the row from the BOM (JLC ignores "DNP" in the LCSC column and places the part anyway).
3. CPL sanity: coordinates within the board (Flux's CPL had negative Y — check origin/sign convention), rotation present for rotated parts. Imported library parts rotated in layout (WAGOs at 180°) came out as rotation 0.
4. Note every "Standard Only" part (`parts.py` shows it in the JLC page; modules, WAGOs, WS2812B, polymer caps were on the reference project) — they require the Standard PCBA tier; on Economic they come back unpopulated.

## On jlcpcb.com
- PCB options: layers, dimensions (from Flux's export report), surface finish (ENIG 1 µ"), via covering (Plugged on 4-layer), impedance control only if the layout was done for it, and then select the same stackup name used in `scripts/impedance.py`.
- After BOM upload, audit **in the web UI, not the downloadable XLS** (the XLS is a snapshot and doesn't reflect later edits). Use screenshots from the user if needed, and refer to rows by designator. Say explicitly which rows you could and couldn't see.
- Rows with qty 0 = Standard-Only on Economic tier, or unselected. "N parts confirmed" doesn't mean all populated. For a 0-qty row the user must search the exact part number and select it.
- **Placement preview: check every polarized and edge-oriented part** (connectors, diodes, LEDs, ICs, modules) before paying. Fix rotation with JLC's rotate tool or the CPL, not with a support note (WAGOs showed rotated 90° and were left to JLC support). When unsure, choose "Confirm Parts Placement: Yes".
- There is no "assembly remark" field. Notes go to JLC support after ordering; DFM review is the backstop, not the plan.
- Moisture-sensitive parts (e.g. WS2812B) need baking — accept it.
- Sanity-check total: reference project, 5 boards, ~150 placements, 4-layer, Standard PCBA ≈ $340 before shipping. A total far below expectation usually means unpopulated rows.

## Customs
Raise this with the user **before** checkout: JLC asks for a product category, HS code and description, and the choice affects duty. The declaration must accurately describe the goods, and the importer is responsible for it. Don't pick a code from memory; have the user confirm classification and current rates with the official tariff schedule (US: hts.usitc.gov) or a customs broker.

## Close-out
Write the final codes (including order-time substitutions) back into every bom.md and full-bom.md, record the outcome and actual costs, and update the project's lessons file.
