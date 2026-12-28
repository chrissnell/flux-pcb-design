---
name: flux-pcb-design
description: End-to-end methodology for designing a PCB with Flux.ai (via the Flux MCP) and ordering it assembled from JLCPCB, while doing as much research, part selection, datasheet verification and planning as possible in Claude to conserve Flux ACU credits. Use this skill whenever the user wants to design a circuit board, start a new hardware/PCB project, pick components for a board, write or dispatch a Flux prompt, drive Flux schematic capture or layout, audit pinouts against datasheets, check LCSC/JLCPCB stock or prices, prepare a JLC BOM/CPL, order PCBA, or work out controlled-impedance trace widths (50 Ω, 90 Ω USB, 100 Ω differential, coplanar) on a JLC stackup — even if they don't say "Flux" or "skill". Also use it for looking up LCSC part numbers, Basic vs Extended status, or datasheet pin tables.
---

# Flux.ai + JLCPCB PCB design

Claude does the thinking for free; Flux executes. Every decision that can be made in markdown is made in markdown, verified against live catalog data and manufacturer datasheets, and only then sent to Flux as a complete, unambiguous brief. Flux bills per agent run (ACU), and the expensive runs are the ones where it has to stop and ask, rebuild a part, or redo work because the brief was wrong.

This methodology comes from a real project, called "the reference project" throughout: a generic ESP32 temperature sensor board. It was completed, but cost ~67 ACU for schematic capture and ~194 ACU for layout. Nearly all of the overrun traces to a handful of process failures, which the rules below exist to prevent.

## Ground rules (and why each exists)

1. **No part number, stock figure or price from memory — ever.** Every LCSC code comes from `scripts/parts.py` (live JLC/LCSC APIs) and is read back: value, package, tolerance, stock, Basic/Extended. On the reference project, Claude filled 28 BOM rows from a remembered map; 8 were wrong (C22548 is 1 kΩ not 1 MΩ, C17888 is a 0 Ω jumper, C25079 is 120 Ω 0402…), Claude then "verified" its own codes, and the user caught them on the JLC order page. Module/price comparisons from memory were wrong too. If a lookup fails, say so — don't fill the gap.
2. **No pinout from memory or third-party pages.** Pin tables come from the manufacturer datasheet for the exact package suffix, extracted as text (`parts.py datasheet`), and the audit quotes the table with page/table number. Five of seven reference-project subsystems reached Flux with wrong pinouts (mirrored ESP32 pins, every SHT40 and WS2812B pin wrong, a TVS with no ground). An audit agent even reported one wrong pinout as "exactly matches" — hence quoting, not asserting. See `references/datasheet-audit.md`.
3. **SMT-only by default.** Any through-hole part is a red flag that must be shown to the user as a distinct decision, not a row in a table. THT slipped in through three rubber-stamped gates and had to be designed back out.
4. **Flux messages: check length mechanically, put bulk in attachments.** `content`/`message` cap at 1000 chars and fail with the misleading `"Expected The message itself"`. Run `scripts/flux_msg.py check` before every send — a remembered rule still produced 10+ rejections in one session. See `references/flux-mcp.md`.
5. **One change, every file.** When a part or decision changes, edit the originating phase's files in place *and* grep every `flux-prompt.md` (and BOM) for the designator/part and update them all with exact MPN + LCSC code. Amend-in-place without propagation let Flux "correct" two user decisions back to old parts during layout.
6. **Never claim "verified" for something you didn't check.** Say which rows/pins you checked against what source, and list what you couldn't see. Repeated false "✅ all verified" claims during ordering cost time and trust.
7. **Don't overrule Flux on pins or geometry without the datasheet.** Flux's pin and orientation flags were right every time on the reference project; Claude's override attempts were wrong.
8. **The user decides spending and preferences; Claude decides engineering details.** Stop before any credit-spending Flux call with a cost estimate. Stop for anything user-facing (connectors they touch, things they buy, assembly labor, cost tier). For IC-level engineering, give one recommendation.
9. **A matching export and a clean DRC do not show that manufacturing files are right. Audit the files themselves.** A board was ordered with solder paste over its hand-solder holes and on the back of a USB-C connector's shell tabs. DRC passed (it doesn't judge whether paste belongs on a pad) and a fresh export matched (both had the same mistake). Run `scripts/fab_audit.py` on the exact files to be uploaded, before upload and again after any change to the board.
10. **No "ready to order", "files are correct" or "nothing needs changing" while any row of the release table is unchecked.** The release gate is in `references/jlc-order.md`. Before proposing any change to the files, ask whether the order has already been placed: once it is in production the advice is to contact JLC to hold assembly, not to re-upload.

## Communicating with the user

Recommendation first, then the reason, in plain English. Define jargon in one line the first time it appears (Iq, V_IH, Kelvin sensing, ENIG, via-in-pad, Extended-part fee). Use AskUserQuestion multiple choice with a recommended option for decisions. During ordering and live debugging, keep replies to ~5 lines with one action; when unsure, say so once and name the one check that would settle it, instead of several speculative essays. Refer to parts by designator.

## Project lifecycle

| Stage | What happens | Flux cost | Read |
|---|---|---|---|
| 0. Kickoff | Questionnaire: assembly, enclosure, power, off-board modules, cost, ACU budget | 0 | `references/kickoff-and-architecture.md` |
| 1. Architecture | Architecture doc, module-vs-discrete decision (live prices), GPIO/net/I²C plan, phase plan with an explicit layout phase | 0 | same |
| 2. Subsystem design | Per subsystem: candidates → Gate A → datasheet/reference → pinout → BOM → Gate B → validation → flux-prompt | 0 | `references/subsystem-design.md` |
| 3. Integration + audit | Pin map, power tree, sleep budget, test points/fiducials as schematic parts, full BOM; **datasheet audit**; **stock gate** | 0 | `references/datasheet-audit.md` |
| 4. Library pre-build | Any part not in Flux's library gets built once, in its own thread | ~2–5 ACU/part family | `references/flux-mcp.md` |
| 5. Schematic capture | One Flux thread per subsystem, all in one project; verify deltas; write back as-built designators | ~2–12 ACU each | `references/flux-mcp.md` |
| 6. Pre-layout gate | Part-level audit of the live schematic, stock re-check, every layout question pre-answered | 0 | `references/layout.md` |
| 7. Layout | Separate dispatches: placement → routing → silk/brand → export | the bulk (~60–75%) | `references/layout.md` |
| 8. Order | Download fab files immediately, `bom-check`, **gate: `fab_audit.py` with zero FAILs, every WARN decided, release table complete**, then JLC BOM/CPL/placement preview, tier, customs | ~3 ACU export | `references/jlc-order.md` |
| 9. Close-out | Write final codes/outcome back to repo; update lessons | 0 | — |

Component-specific knowledge (WAGO 2060, ESP32-S3-WROOM antenna, WS2812B-V6, SHT40, USB-C CC, etc.) is in `references/part-gotchas.md` — read it during stage 2 when any of those parts are candidates.

## Repo layout

```
docs/design/<date>-<project>-architecture.md   what we're building (single source of truth for nets, GPIOs, rails)
docs/process/                                  optional project-specific process overrides
subsystems/<slug>/
  README.md  candidates.md  reference-design.md  pinout.md  validation.md  bom.md
  flux-prompt.md        ONLY a single fenced code block (GitHub copy button = whole prompt)
  flux-prompt-notes.md  everything else about the prompt
  library-notes.md      Flux library part URLs/UIDs, if any were built
subsystems/integration/  pin-map, power-tree, sleep budget, i2c-map, test-points, dfm-notes, full-bom
datasheets/              cached PDFs + extracted text from parts.py (commit the .txt, gitignore the .pdf if large)
.mcp.json                {"mcpServers":{"flux":{"type":"http","url":"https://app.flux.ai/mcp"}}}
```

Follow the user's git conventions (feature branch per stage; no AI attribution in commits).

## Session structure

Run each subsystem phase and each Flux dispatch in a **fresh session** launched with a self-contained handoff prompt; continuity lives in the repo files, not in conversation memory. One orchestrator session owns the architecture doc and writes handoffs, and must **re-read the finished subsystem files before writing each handoff** — reference-project handoffs written from memory carried stale parts (SHT41 after SHT40 was chosen, JST-SH after the connector changed). Handoffs carry constraints and open questions, not pre-made mechanical choices (board size, connector family for user-bought modules) — those were overturned at gates twice. Don't edit the architecture doc while a phase session is running on it.

Templates: `assets/handoff-design-phase.md`, `assets/handoff-flux-dispatch.md`, `assets/validation-outcome.md`.

## Tools

| Need | Use |
|---|---|
| Stock, price, Basic/Extended, package, datasheet URL for C-codes | `python3 scripts/parts.py lookup C8678 C2913202` |
| Find candidates ("22uH 6045", "SS34 SMA", "100nF 0603 X7R") | `python3 scripts/parts.py search "<terms>" [--basic] [--min-stock 5000]` |
| Audit a BOM (stock vs qty × boards, value and package match, Extended count) | `python3 scripts/parts.py bom-check subsystems/*/bom.md --boards 5` |
| Datasheet text for pin tables | `python3 scripts/parts.py datasheet C2913202 --dir datasheets --grep "Pin"` |
| Flux message length / attachment body | `python3 scripts/flux_msg.py check msg.txt` · `python3 scripts/flux_msg.py body subsystems/x/flux-prompt.md` |
| Controlled-impedance trace width or impedance on a JLC stackup | `python3 scripts/impedance.py width 90 --stackup JLC04161H-7628 --spacing 6` · `z <width>` for the reverse · `stackups --layers 4 --thickness 1.6` to list builds |
| Audit the gerbers, drills, BOM and CPL before upload (paste, mask, holes, alignment, who solders what) | `python3 scripts/fab_audit.py fab/gerbers.zip --bom fab/BOM.csv --cpl fab/CPL.csv --hand J1,J2 [--board x.kicad_pcb] --decisions fab/decisions.json --render scratch/fab` |
| Datasheet not on LCSC | Manufacturer URL via WebFetch; if the summary says "unreadable", run `pdftotext -layout` on the raw PDF the harness saved under tool-results |
| Is a part in Flux's library? | `https://www.flux.ai/search?type=components&q=<MPN>` — JS-rendered, needs a browser tool (Playwright) |

Script paths are relative to this skill's directory. `parts.py` needs only Python 3 stdlib (plus `pdftotext` from poppler for datasheet text). `impedance.py` is stdlib-only and fully offline; its JLC stackup table is a dated snapshot, so confirm the stackup is still offered when ordering. `fab_audit.py` is also stdlib-only and offline. JLC's search is the authority for what JLC can place; `NOT-IN-JLC-ASSEMBLY` means the part exists at LCSC but can't be assembled by JLC.
