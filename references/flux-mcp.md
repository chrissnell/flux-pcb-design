# Driving Flux through the MCP

## Setup
Project-scoped `.mcp.json`: `{"mcpServers":{"flux":{"type":"http","url":"https://app.flux.ai/mcp"}}}`. Auth expires during long sessions (4× in one day on the reference project) — when a call fails on auth, ask the user to re-authenticate (`/mcp`), then resend the same content verbatim. For multi-hour runs, suggest `caffeinate -i -w <claude pid>` so the machine doesn't sleep.

## Free vs paid
- **Free:** `list_projects`, `get_project`, `list_threads`, `get_thread`, `wait_for_thread`, `get_messages`, `get_components`, `get_nets`, `get_bom`, `get_layout`, `get_layout_image`, `get_files`, `ask_project_wiki` (may lag — use get_* for truth). Use these liberally.
- **Paid:** `create_thread`, `send_message` — every one that reaches the agent can start a run. That includes test messages, malformed retries that get through, and courtesy "thanks, closing" messages (+0.1–0.3 ACU each). When the work is done, just stop.

## Dispatch sequence
1. Baseline (free): `get_project` → componentCount / netCount / routedTraceCount; `list_threads` → no in-flight thread for this phase. Write the **expected deltas** down (e.g. +23 components, +5 nets, 0 traces).
2. Gate C with the user: one-line summary, expected deltas, **ACU estimate** (table below), concerns. Wait for an explicit go; approval from an earlier session doesn't carry over.
3. Build the cover letter (≤ 950 chars, checked with `flux_msg.py check`) and the attachment body (`flux_msg.py body subsystems/<slug>/flux-prompt.md`).
4. **One call:** `create_thread(project, name, message={content: <cover letter>, attachment: {name: "<slug>.md", content: <body>}})`. Attachments take up to 10 MB — a 21 KB layout brief fits in one. Don't use a placeholder thread followed by `send_message` (the placeholder starts its own run), and don't chunk a brief into many messages (each chunk after the active run finishes starts a new run).
5. `wait_for_thread(thread, wait_token, timeout_seconds=300–600)`. On `working`/timeout, call again without the token. Don't poll get_thread in a loop. Terminal states: `done_needs_input`, `done_success`.
6. `get_messages(thread, sort_order="desc", limit=3)` — read the `copilot` messages.
7. If Flux asks: anything matching the brief's "pause and ask" list, any topology change, any substitution, anything user-facing → surface to the user verbatim with your recommendation; don't answer on their behalf. Pure engineering confirmations the brief already settles → answer.
8. Reply on the **same thread** in **one consolidated message** answering every open item: prose, no wide tables, ≤ 950 chars checked; bulk goes in another attachment. A message only joins the agent's run if that run is still active — so never send a series of "supersedes previous" directives; decide first, send once.
9. Verify (below), write the outcome into validation.md, stop for user review before committing.

## Typical Flux behaviour
- **First run is a review gate (~0.7–1.3 ACU):** Flux checks every SKU against its library and pins against datasheets it fetches, and pauses on discrepancies before editing — if the prompt has a "Pause and ask" section. Its pin findings were correct every time.
- **Child threads** do the work: "… Schematic Capture" (3.5–9 ACU), "… Review/Verification" (1.4–2.2 ACU, worth it — it caught a real pinout bug). They show in `list_threads` with `parentThreadUrl`. Report **`acusSpent`** (thread + children), not `ownAcusSpent` — mixing them produced a false "12× cheaper" claim that was copied into later prompts.
- **Renames designators** to avoid collisions (U_SHT→U8, SW1→SW_UP, D1→LED_SYS) and invents names for unnamed internal nets. Read the final message for the as-built designators.
- **Cannot map one schematic pin to two pads.** For parts with two pads per pole (WAGO 2060), use two pins per pole (`P1a`/`P1b`) with a warning in the symbol description, and verify with `get_nets` that each pair shares a net.
- If ACUs run out mid-run, in-progress children are abandoned (the reference project stranded ~5.5 ACU of work). Check the balance against the estimate before big dispatches.
- Flux does not generate manufacturing files until asked; when it does, the signed download URLs expire within minutes.

## Cost reference (reference project actuals)

| Work | ACU |
|---|---|
| Clean schematic phase, all parts in library, no pauses (4 parts) | ~2 |
| Typical schematic phase (8–25 parts, one clarification, review child) | 7–12 |
| Schematic phase with wrong pinouts + library builds + ACU exhaustion | 25 |
| Library part family build (own thread) | 3–5 |
| Layout: brief + Q&A + part swaps | ~8 |
| Placement (150 parts) | ~25 |
| Routing to zero opens (including recovery) | ~75 |
| Silk directives (one clean pass) | 3–8 (reference project: 28, from four superseding directives) |
| Branding per pass | 5–12 |
| Manufacturing export | ~4 |

The lever is a clean brief: every pause, library build and "supersedes previous" message is paid.

## Post-dispatch verification (all free)
1. `get_project` deltas vs expected. Net delta high → a boundary net was renamed/added; low → something collapsed onto an existing net.
2. `get_components(designators=[…as-built…])` → partName, MPN, LCSC, Manufacturer, package, `partUid` for pre-built library parts. Check the LCSC **property value** against the design (the reference project shipped a schematic part property of 10 kΩ where 5.1 kΩ CC resistors were intended, and an SOD-123 diode code on an SMA design).
3. `get_nets` → every boundary net present with expected endpoints; internal nets have exactly the expected endpoints.
4. `routedTraceCount` unchanged in schematic phases.
5. ERC: classify each flag as expected (boundary open until a later phase) / false positive with root cause / real. Either fix known false positives (e.g., library symbol pin types) in a cheap symbol-only thread or record them, so a new real one stands out.
6. **Write back as-built designators** into pinout.md/bom.md, and grep later phases' prompts for the old names (7 stale references reached the reference project's layout brief).
7. Append the outcome section (`assets/validation-outcome.md`), amend prompts in place for anything Flux corrected, then stop for user review.

## Library part builds
For parts missing from Flux's library (check `flux.ai/search?type=components&q=<MPN>` with a browser tool; the page is JS-rendered), build them in a dedicated thread before the phase that uses them:
- Cover letter: "library build only — do not place instances on the schematic; deliver part URL + UID".
- Attachment: datasheet URLs (manufacturer + mirrors, STEP if available), pad **topology** and pin-1 convention, metadata (MPN, Manufacturer, LCSC, Part Class, Allow Substitutes = No, package name, description), acceptance criteria (pad count, pin→pad map).
- **Don't transcribe land-pattern dimensions from a drawing you read through a lossy tool** — Claude read callout offsets as pad sizes and Flux refused the overlapping pads. Point Flux at the manufacturer's recommended land pattern and constrain topology only.
- Verify `componentCount` unchanged afterwards; record URL/UID in `library-notes.md`; reference the UID in every prompt that uses the part; and **back-fill every earlier instance** where a placeholder was accepted (the reference project's WAGO build updated one phase and left the Phase 1 stand-ins, which surfaced at layout).
