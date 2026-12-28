# Stage 0–1: Kickoff and architecture

Every preference below surfaced late on the reference project and caused rework — some of it after Flux had already captured the schematic. Asking up front costs a few minutes; asking late cost connector re-searches, an amended Phase 1, and parts reverting during layout.

## Kickoff questionnaire

Ask before writing the architecture doc. Batch into AskUserQuestion calls (multiple choice + recommended default); skip anything the user already answered.

**Assembly and mechanics**
1. Assembly: JLC PCBA, top-side SMT only? Default **all-SMT; any THT is a separate red-flag decision**. If THT is ever OK, who solders it (JLC THT service or the user)? Which parts is the user happy to hand-solder (e.g., USB-C shell tabs)?
2. Single- or double-sided assembly?
3. Enclosure: type (3D-printed? off-the-shelf?), mounting (M3/M4 into heat-set inserts?), which wall cables exit through. Fixed board size, or let the layout tool minimize size under constraints? (On the reference project: no prescribed size; minimize cost while leaving room for RF.)
4. Off-board modules (displays, sensors, antennas): **which exact product/listing will you buy?** Get a link or photo — it decides connector family and pitch. (The handoff assumed a JST-SH OLED; the modules actually bought had 2.54 mm pins.)
5. Connector style per interface (push-in WAGO-style terminals, headers, JST), SMT for each.
6. Field serviceability: anything user-changeable in the field? Are loose parts (jumper shunts) acceptable? Solder bridges? (On the reference project both were ruled out: loose jumpers get lost in the field.)
7. Test points: wanted? If yes they are **schematic parts from the first schematic phase** (Flux cannot attach nets to bare pads).
8. Branding/silk: logo, name, URL? Get the final artwork as an SVG at a stable HTTPS URL now, not at the end.

**Power and electrical**
9. Every power source: voltage range (not just nominal), AC vs DC, auto- vs manual-select, battery chemistry and connector.
10. Sleep/duty-cycle and battery-autonomy targets.
11. Exact part numbers + datasheets for every external sensor/peripheral, and which modes/pins will be used (e.g., serial vs PWM vs analog output; trigger pin; supply-noise requirement).
12. Radios/antennas: on-module antenna vs connector; future expansion (cellular, etc.) to reserve pins/space for — or explicitly not.

**Cost and process**
13. Per-board cost target, order quantity, and what "expensive" means (e.g. ignore differences of cents, flag differences of dollars).
14. JLC Extended-part fee: explain it (~$3 setup per unique Extended part per order) and agree a rough cap. Explain "Standard Only" parts force the more expensive Standard PCBA tier.
15. Price threshold below which alternatives needn't be researched (default: commodity parts < $1 @ qty 10 → availability only).
16. Explanation depth (default plain English).
17. Flux plan tier and ACU budget; remind that layout will be the majority of spend and the account should be topped up before it.
18. Git: branch per stage? push after each phase?

Record answers in the architecture doc's "Requirements & preferences" section and repeat the hard rules (SMT-only, no loose parts, etc.) in every handoff and every flux-prompt.

## Architecture doc contents

- Requirements & preferences (from the questionnaire)
- Block diagram (ASCII is fine) and subsystem list with owners of each boundary
- **Module vs discrete decision** for MCU/radio with *live* `parts.py lookup` price/stock for each option, plus: memory/flash needs, band variant (e.g., 915 vs 868 MHz), certification, "Standard Only" status, and the layout cost of discrete RF (matching network, keep-outs, antenna placement questions — several Flux layout pauses on the reference project were RF). The reference project discovered after ordering that a RAK3112 module (ESP32-S3 + SX1262, C51883855) existed at JLC; Claude had wrongly said from memory that it was pricier and not stocked.
- Pick memory/PSRAM variants **before** pin allocation (switching ESP32-S3 N16R2→N16R8 late consumed IO35–37 and forced strap-pin use).
- Power tree with every rail, source, load and expected current
- GPIO budget (named nets, not just numbers), I²C address map, reserved pins
- Mechanical constraints (not dimensions unless the user fixed them)
- Phase plan (below)

## Phase plan

Typical split for a sensor node (adapt per project):

1. Power management
2. MCU core
3. Radio
4. External sensors / I/O
5. Internal sensors
6. UI
7. Connectors + mechanical constraints (board-edge parts, mounting, keep-outs) — design only
8. Integration review — pin map, power tree, sleep budget, I²C map, **test points and fiducials as schematic parts assigned to a schematic phase**, DFM notes, full BOM, datasheet audit, stock gate
9. **Whole-board layout** — its own phase, with its own ACU budget, dispatched only after all schematic phases are captured in one Flux project

Say clearly in the plan that schematic phases do no PCB work and layout is one whole-board phase at the end: per-subsystem layout is pointless before the pin map, outline and connectors are final. On the reference project nobody said this, the user discovered late that no layout had happened, and a schematic phase's Flux run spent 1 ACU flagging "board has only a default outline" which was deferred to a phase that didn't exist. Any "deferred to phase N" must name a phase that exists in this plan.

No "Phase 0 mechanical" before schematics — outline and holes are decided as part of layout constraints.
