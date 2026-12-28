# Stages 6–7: Pre-layout gate and whole-board layout

Layout is where the money goes: the reference project spent ~194 ACU on layout against ~67 for all schematic work, and the Gate-C estimate was a reused schematic-phase number (8–15 ACU). Almost every expensive stretch traces to a question the brief left open, a part that didn't match the brief, or a directive changed mid-run.

## Pre-layout gate (free)

1. **Part-level audit of the live schematic.** For every designator the brief names, `get_components` and compare partName, MPN, LCSC, package and footprint with the brief — designator existence is not enough. The reference project's first layout run paused on three mismatches: placeholder terminals never replaced with the WAGO library part, jumpers that had reverted to a different part family, and a default footprint on a polymer cap.
2. **Designator re-sync.** Replace every pre-Flux designator in the brief with the as-built one.
3. **Stock re-check:** `parts.py bom-check` across all BOMs. Footprints lock now.
4. **Every BOM line has a real LCSC code** in the schematic part properties, so Flux's exported BOM has no blanks to fill by hand.
5. **Test points and fiducials already exist as schematic parts.** Flux cannot attach a net to a bare pad (three approaches rejected, ~30–50 ACU on the reference project). Don't write "no new schematic symbols" into the brief unless the user really means schematic symbols — the user's actual concern was silkscreen.
6. **Placeholder debt** from earlier phases is cleared.
7. **Footprint review: decide paste per side for every through-hole pad.** List each one with who solders it (JLC or the user) and paste top / paste bottom, and put the list in the brief. This includes connector shell tabs and unplated locating pegs.
   - Hand-soldered, empty and mounting holes: no paste on either side. This is the default.
   - Tabs on a part JLC reflows: paste on the part's own side only, and only if paste-in-hole is intended. Never on the opposite side.
   - Unplated pegs, test pads, fiducials and solder jumpers: no paste.
   - In KiCad, look for `(layers "*.Cu" "*.Paste" "*.Mask")` on through-hole pads; `*.Paste` puts paste on both sides. DRC does not flag it.
8. ACU balance ≥ the estimate (below) plus margin.

## The brief must pre-answer

Each of these was decided mid-dispatch on the reference project at real ACU cost. Get the user's answer (AskUserQuestion, plain-English one-liners for jargon) before dispatch, and write it into the brief.

**Mechanical / RF**
- Board envelope: fixed, or "minimize, max W × H"; mounting holes (size, positions or constraints); what outline growth needs approval.
- Module antenna: **overhang past the board edge** (Espressif's recommendation for ESP32-S3-WROOM; default) vs flush; keep-out applies to which layers.
- Edge connectors: which face points at the edge (wire-entry / plug side), copper setback from edge (e.g. 0.5 mm), plastic-overhang tolerance. For WAGO 2060, see `part-gotchas.md` and include the orientation as a precondition.
- Jumper/header pitch and clearance (3.3 mm collided; 4.0 mm worked).
- Reserved zones (future expansion): keep or drop — decide now.
- RF connector keep-out scope and pigtail exit direction.

**Electrical layout rules**
- Stackup and plane policy (e.g. 4-layer: L2 solid GND, no signals; are power cuts on L2 acceptable?).
- **Kelvin sensing** for current shunts ("separate thin sense traces from each shunt pad straight to the sense amp, not shared with the load current path"): length-match tolerance; no test point branching off a sense pad.
- USB 2.0 FS: single-ended routing with short matched lengths is fine — say so, or order impedance control explicitly. Don't require 90 Ω coupled routing without impedance control. When a net does need it, get the width from `scripts/impedance.py` for the exact JLC stackup, layer and reference plane, and give Flux the width, spacing, gap and stackup name as numbers. Defaults follow JLC's calculator (Er 4.3, solder mask on).
- Exposed thermal pads: via-in-pad yes/no and **unfilled** (cheap, fine for low average power) vs filled-and-capped (expensive); number of vias expected.
- Sensor-specific: e.g. SHT4x — no copper flood under the sensor, die pad unsoldered, thermal slot.
- Ground stitching expectations.
- Fab options: surface finish (ENIG, 1 µ" gold is enough — 2 µ" added ~$18), via covering (JLC 4-layer only offers Plugged).

**Silk and branding** — send once, complete:
- Policy: global ruleset "suppress all component silk", then exception labels only for board-edge connectors (function + per-pole markers), user-visible UI (`BOOT`/`RST`, button/LED glyphs), user-set jumpers (position names + group header). No reference designators, TP labels or warnings.
- **Exact label text** for every label (e.g. `-` / `+`, not `S` / `G`, which ran together with the neighbouring label).
- Brand artwork: one final SVG at an HTTPS URL, with side, size and position. Flux mirrors bottom-side text itself. (Three branding passes cost ~17 ACU because the final logo arrived last.)

**Authority**
- What Flux may decide alone vs what must be surfaced (outline growth, antenna clearance, part substitutions, anything that changes the schematic).

## Dispatching layout

Split into separate dispatches, each with its own estimate, Gate C, and stop for review:

1. **Placement** (~25 ACU / 150 parts) → review with `get_layout_image`; check orientation of every edge and polarized part.
2. **Routing** (budget 40–80 ACU) — ask for zero opens and DRC clean in categories that matter (shorts, opens, clearance, keep-out violations); DRC totals vary by profile, so don't compare totals.
3. **Silk + branding** (one directive; 5–15 ACU).
4. **Manufacturing export** (~4 ACU, see `jlc-order.md`).

Use the attachment form for the brief (`flux-mcp.md`). Kickoff cover letter: "Read the attached brief fully. Treat every rule as binding; if any conflicts with the schematic as it stands, pause and surface it — don't relax a rule silently."

When Flux reports a geometric problem (orientation, overhang, clearance), check the datasheet before contradicting it. On the reference project, Flux correctly flagged WAGO wire-entry faces pointing inboard; Claude argued the 3D model was mislabeled and was wrong.

## After layout
- Append the outcome to `subsystems/<layout-slug>/validation.md` (ACU per dispatch, decisions made, deviations from the brief).
- Amend the brief in place with what actually happened, so it describes the board that exists.
