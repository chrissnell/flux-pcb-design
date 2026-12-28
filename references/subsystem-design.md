# Stage 2: Subsystem design (all in markdown, zero Flux cost)

Produces `subsystems/<slug>/` from which a future engineer — or Flux — can build the subsystem without talking to anyone.

## Steps

### 1. Scope and interfaces → README.md
Role (2–3 sentences). Every signal/rail/connector crossing the boundary, named exactly as in the architecture doc, with voltage, direction and owner of the other end. Add a "What this phase does NOT do" list naming neighbouring subsystems' parts (prevents duplicate pull-ups, caps, etc.).

### 2. Candidates → candidates.md
For each significant part, `parts.py search` / `lookup`, then record:

```markdown
## <slot, e.g. "3.3V buck-boost">
**Role:** one line
### Recommendation: <MPN>
- LCSC C##### · Basic|Extended · **SMT|THT** · Standard-Only? y/n
- Stock N as of YYYY-MM-DD · $x @1 / $x @10 / $x @100   (from parts.py, not search snippets)
- Key specs (3–5 that matter here) · Why this one
- Substitution envelope: what an order-time swap may change (e.g. "any 22 µH shielded 6045, Isat ≥ 2.0 A")
### Alternative A — cost|functionality ...
### Alternative B — cost|functionality ...
```

Alternatives must be either cheaper or better (functionality) — not neither. **Cheap-item exemption:** commodity parts under $1 @ qty 10 (R, C, LED, diode, basic FET, tact switch, standard connector) need only a live availability lookup, no alternatives — unless tolerance/quality is load-bearing (regulator feedback resistors, crystals, specific low-ESR or polymer caps, TVS arrays, anything mission-critical).

**Stock preferences** (the reference project hit order-time shortages on all of these): prefer JLC Basic or stock > ~20× the order need; avoid odd C0G 0603 values (18 pF, 470 pF were zero-stock at order time — pick values that exist or pre-approve X7R where acceptable); power inductors > 2 A in 6045 are thin; check Flux-library presence for anything exotic (a library build costs 3–5 ACU; an Extended alternate costs a recurring JLC fee — usually build once).

### ── Gate A: component selection
Present the recommendations as a table that **includes Mount (SMT/THT) and Basic/Extended columns**; call out every THT or Extended row in prose above the table. Get approval. For IC choices, one recommendation is usually enough; spend the user's attention on user-facing items (connectors, things they buy or touch, assembly labor).

### 3. Datasheet + reference design → reference-design.md
For each approved part: `parts.py datasheet <code> --dir datasheets` (or manufacturer URL). Record datasheet URL, the reference/typical-application figure, and pin-by-pin connection intent with component values and layout constraints ("CBOOT within 5 mm of SW"). Match the manufacturer reference circuit unless a deviation is documented with a reason (reference project deviations — ESP32 bulk 10 µF vs Espressif 22 µF, IO0 100 nF cap — were all flagged by Flux).

If the manufacturer datasheet can't be obtained as text: **stop and say so.** Never fill from memory or hobby sites — the CN3722 charge divider derived that way would have charged a 3.6 V LiFePO4 cell to ~7.4 V.

### 4. Pinout → pinout.md
Every connected pin and every NC pin, **for the exact package suffix**, with a citation:

```markdown
## <MPN> (<package>) — datasheet <URL>, Table N p.M
| Pin | Name | Dir | Net | Notes |
```

Multi-pad parts with internally tied terminals (4-pad tact switches, WAGO poles): describe **topologically** ("either terminal of pole A → NET_X") rather than by pin number. Undecided MCU pins use symbolic names (`ESP32:VRADIO_EN`) until the integration pin map — don't invent GPIO numbers.

### 5. Ancillaries
Every passive/support part from the reference circuit, each with a live-looked-up LCSC code. **No "commodity — resolve at order time" rows**: that deferral created 28 blank BOM rows on the reference project, which were then filled from memory with wrong codes.

### ── Gate B: full subsystem BOM
Same table rules as Gate A.

### 6. Validation → validation.md
Rails within every part's ratings (use worst case: rail tolerance, drops — a WS2812B-V6 3.3 V-minimum warning was dismissed with "within window" when 3.3 V −2 % already isn't); GPIO conflicts and strap pins; I²C addresses; logic-level compatibility (V_IH/V_OH with real numbers); thermal for anything > 100 mW; keep-outs; sleep state of every part; reserved pins untouched. Recompute every divider/setpoint from the chosen values. Revisions go in a dated "Revisions" section.

### 7. BOM → bom.md
`| Ref | Part | Value | Package | Mount | LCSC | Basic/Ext | Qty | Unit $ | Line $ |` with a "prices as of YYYY-MM-DD (parts.py)" line. Then run `parts.py bom-check subsystems/<slug>/bom.md --boards <qty>` and fix every FAIL. Keep Value and Package columns populated — bom-check compares them against the catalog.

### 8. README.md final
Role, interfaces, selection summary, links, validation summary, BOM subtotal, open questions for integration.

### 9. Flux prompt → flux-prompt.md + flux-prompt-notes.md
Remix search is optional and cheap (one or two Flux searches); the reference project found no usable remix in 8 phases.

`flux-prompt.md` contains **only** one fenced code block (so GitHub's copy button grabs everything). No blockquotes inside. No references to this project's phase plan — Flux doesn't know it ("Phase 7 will pick the SKU" just confuses it). Structure:

```
**Project: <name> — <subsystem>**
<2–3 sentence goal; "schematic capture only — no PCB placement or routing">
### Block N — <function>
**<Ref> = <Mfr> <MPN> (LCSC C#####)** — package, key specs. Pins per datasheet: 1 = …, 2 = …
Connections, component values, per-part LCSC codes and MPN/Manufacturer (saves Flux a metadata pass).
### Nets
Boundary nets consumed/produced: exact names, "do not rename". New internal nets: exact names and count.
### Do not add
Parts owned by other subsystems or that Flux tends to add by reflex (pull-ups the MCU block has, external crystals, series resistors…).
### Pre-approved alternates
<exact LCSC alternates Flux may use silently>
### Pause and ask before placing
- <part> unavailable — do not substitute <reason>
- any pin-level instruction conflicts with the datasheet as you have it indexed
- any change to topology
```

The "Pause and ask" section is what makes Flux's first run a cheap (~1 ACU) review gate that catches discrepancies before it edits anything. Write it for every prompt.

### ── Gate C: Flux prompt approval
Gate C was rubber-stamped every time on the reference project and caught nothing; the errors were caught by the datasheet audit and by Flux. So Gate C's real content is: the audit results for this subsystem (see `datasheet-audit.md`), `bom-check` output, the cost estimate, and the list of THT/Extended/non-obvious decisions. Present that, not the raw prompt.

### 10. Commit
`Phase N: <subsystem> — design complete, Flux prompt ready`. Don't dispatch in the same session.

## Amendments

When a later phase changes an earlier decision:
1. Edit the originating phase's files in place (flux-prompt, pinout, bom, candidates) — never write a later "override" prompt that restates earlier content (Flux bills for re-reading and regenerating).
2. `grep -rn "<designator>\|<old MPN>\|<old LCSC>" subsystems/ docs/` and update **every** prompt/BOM that mentions it, using the exact MPN + LCSC code (generic wording like "pin headers with shorting block" invites Flux to "correct" back to a generic part — it did).
3. Log the change in each affected validation.md under a dated "Revisions" heading.
4. If the subsystem is already captured in Flux, add it to the next dispatch's change list, and track any placeholder Flux accepted ("generic terminal as stand-in") as debt with the phase that will replace it.
