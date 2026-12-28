# Handoff template: Flux dispatch session (fresh session)

Fill every <…>. Read the baseline counts from `get_project` when writing this, and the expected deltas from the phase's bom.md / pinout.md.

```
Use the flux-pcb-design skill (read references/flux-mcp.md before any Flux call).
Dispatch <phase name> of <project> to the Flux agent and verify its output.

Project
- Repo: <path>, branch <branch> (git status must be clean; surface anything uncommitted)
- Flux project: <url>
- Baseline: componentCount=<n>, netCount=<n>, routedTraceCount=<n>
- Last completed thread: "<name>" — do not dispatch onto it; create a new thread

Source of truth: subsystems/<slug>/flux-prompt.md (read all of subsystems/<slug>/ first).
Library parts to reuse (do NOT rebuild): <name — URL — UID — LCSC>, or "none".

Pre-dispatch (all free):
1. Re-run the datasheet audit for anything amended since the last audit (references/datasheet-audit.md).
2. parts.py bom-check subsystems/<slug>/bom.md --boards <N> → zero FAIL.
3. get_project counts match the baseline; list_threads shows no in-flight thread for this phase.

Gate C — STOP and show me: one-line summary, expected deltas (+<c> components, +<n> nets, 0 traces),
ACU estimate with reasoning, concerns. Wait for my explicit "go".

Dispatch: one create_thread with cover letter (≤950 chars, flux_msg.py check) + attachment
(flux_msg.py body). Wait with wait_for_thread (300–600 s, loop without token on timeout).

Surface to me, don't answer:
- <phase-specific substitutions that must not happen silently, with reason>
- any topology change, any part substitution not pre-approved, anything in the prompt's "Pause and ask"
Silent alternates allowed: <exact codes>, or "none".
Reply to Flux in one consolidated message per round, ≤950 chars, prose.

Verify after done_success (references/flux-mcp.md §Post-dispatch verification), write back as-built
designators, grep later prompts for old names, draft the validation.md outcome section
(assets/validation-outcome.md). Do not commit — show me the diff.
Report: thread URL, delta table, total acusSpent, open decisions.
```
