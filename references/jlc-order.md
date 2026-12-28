# Stage 8: Export and JLCPCB order

Ordering took ~12 hours on the reference project, mostly BOM rework. With real LCSC codes in the schematic and `bom-check` before export, it should be a short checklist.

## Export from Flux
Ask Flux explicitly (≈4 ACU): Gerbers with JLC layer naming, PTH + NPTH Excellon, BOM CSV (`Comment, Designator, Footprint, LCSC Part #`), CPL CSV (`Designator, Mid X, Mid Y, Layer, Rotation`). Flux returns signed `flux.ai/fx/…` URLs **in the thread message** (not project Files), and they expire within minutes: `curl -L -o` them immediately into `fab/`, check non-zero sizes; if they've expired, ask the user to download from the Flux UI.

## Before upload
Ask first: **"Has this order already been placed?"** If it has, go to "If the order is already placed" below.

1. **Ask the user "What will you hand solder?"** Do this before upload, with a list of every through-hole part and connector tab to choose from. Check the answer against the BOM, the CPL and both paste layers: hand-soldered parts are in neither file and have no paste. The answer goes into `--hand` in step 6; if JLC places a connector but the user solders its tabs, list the pads (`J_USB.SHIELD`), not the part.
2. `parts.py bom-check fab/BOM.csv --boards <N>` → zero FAIL. Any blank LCSC cell gets a **looked-up** code, never a remembered one.
3. Parts the user will hand-solder or doesn't want placed: remove the row from the BOM (JLC ignores "DNP" in the LCSC column and places the part anyway).
4. CPL sanity: coordinates within the board (Flux's CPL had negative Y — check origin/sign convention), rotation present for rotated parts. Imported library parts rotated in layout (WAGOs at 180°) came out as rotation 0.
5. Note every "Standard Only" part (`parts.py` shows it in the JLC page; modules, WAGOs, WS2812B, polymer caps were on the reference project) — they require the Standard PCBA tier; on Economic they come back unpopulated.
6. **Run the audit on the exact files to be uploaded:**
   ```
   python3 scripts/fab_audit.py fab/gerbers.zip --bom fab/BOM.csv --cpl fab/CPL.csv --hand J1,J2 \
     [--unpopulated R9] [--board x.kicad_pcb] --decisions fab/decisions.json --render scratch/fab
   ```
   - **Zero FAILs.** Fix the design and re-export. Use `--allow-paste`, `--allow-no-paste`, `--allow-missing` or `--ignore` only when the user has agreed that the exception is intended, and list each one in the release table. "Not checked" is a FAIL, not a formality.
   - **Every WARN decided with the user**, and the decision written in `fab/decisions.json`. For paste-in-hole, write who solders the tab and how.
   - Read the through-hole table to the user: each row says who solders that pad.
7. **Look at the paste layers for both sides as images** (`paste-top.png`, `paste-bottom.png` from `--render`), then the silkscreen. Dark red is paste over a hole; magenta rings mark FAILs; bottom images are mirrored, as seen from the back. Write what you saw under `looked` in the decisions file.

## Release gate
Before telling the user the files are ready, give them a release table with one row per output: each copper, mask, paste, silkscreen and outline layer, drills, BOM and CPL. Columns: **what was checked, how, result, NOT checked**. `fab_audit.py` prints it; add what you checked by other means (DRC, `bom-check`, images), and keep the NOT checked column.

- Record the zip's SHA-256 next to the table (the script prints it).
- Any change to the zip voids the release: rerun everything, including the images and the WARN decisions. The decisions file holds the hashes of the zip, BOM and CPL, and the script ignores it if any of them differs.
- While any row is FAIL or UNCHECKED, do not say "ready to order", "files are correct" or "nothing needs changing". Say which rows are open.
- Exit code 0 only means no FAILs. The files are released when the last line starts with `PASS`.

## If the order is already placed
Re-uploading does not change a board that is in production. Ask what the order page shows. If assembly may not have started, have the user contact JLC support at once with the order number, ask them to **hold assembly**, and describe the exact problem (layer, part, pads). Then ask JLC what can still be changed. Fix the design files too, so the next order is right, and say clearly that the fix does not reach the current one.

## On jlcpcb.com
- PCB options: layers, dimensions (from Flux's export report), surface finish (ENIG 1 µ"), via covering (Plugged on 4-layer), impedance control only if the layout was done for it, and then select the same stackup name used in `scripts/impedance.py`.
- After BOM upload, audit **in the web UI, not the downloadable XLS** (the XLS is a snapshot and doesn't reflect later edits). Use screenshots from the user if needed, and refer to rows by designator. Say explicitly which rows you could and couldn't see.
- Rows with qty 0 = Standard-Only on Economic tier, or unselected. "N parts confirmed" doesn't mean all populated. For a 0-qty row the user must search the exact part number and select it.
- **Placement preview: check every polarized and edge-oriented part** (connectors, diodes, LEDs, ICs, modules) before paying. Fix rotation with JLC's rotate tool or the CPL, not with a support note (WAGOs showed rotated 90° and were left to JLC support). When unsure, choose "Confirm Parts Placement: Yes".
- Remarks: there **is** a remark field. "Remark" was visible on the Quote & Order page on 2026-12-28, and JLC's help pages describe a remark field at ordering plus a separate "PCBA remark" under the assembly Advanced Options (they describe it for parts that need secondary processing). JLC warns that orders with an English note take longer to review. Labels move, so check the live page. Use a remark to state something the files can't, such as "J1 is left empty; customer solders it". Never use one instead of fixing a file. DFM review is the backstop, not the plan.
  Sources: jlcpcb.com/help/article/instructions-for-ordering, jlcpcb.com/help/article/introduction-smt-mechanical-assembly-components
- Moisture-sensitive parts (e.g. WS2812B) need baking — accept it.
- Sanity-check total: reference project, 5 boards, ~150 placements, 4-layer, Standard PCBA ≈ $340 before shipping. A total far below expectation usually means unpopulated rows.

## Customs
Raise this with the user **before** checkout: JLC asks for a product category, HS code and description, and the choice affects duty. The declaration must accurately describe the goods, and the importer is responsible for it. Don't pick a code from memory; have the user confirm classification and current rates with the official tariff schedule (US: hts.usitc.gov) or a customs broker.

## Close-out
Write the final codes (including order-time substitutions) back into every bom.md and full-bom.md, record the outcome and actual costs, and update the project's lessons file.
