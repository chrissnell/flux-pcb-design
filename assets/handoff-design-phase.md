# Handoff template: subsystem design phase (fresh session)

Generate this **after re-reading** the architecture doc and every finished subsystem's README.md and pinout.md. It must work in a new conversation with no prior context. Carry constraints and open questions — not pre-made choices on user-facing mechanics.

```
Use the flux-pcb-design skill. You're joining an in-progress hardware project: <one-line product description with key parts>.
Phases <list> are complete under subsystems/.

Read in full before doing anything:
1. docs/design/<date>-<project>-architecture.md — requirements, preferences, nets, GPIO map.
   Hard rules from it: <SMT-only; no loose parts in the field; …>
2. subsystems/<prior>/README.md + pinout.md — <exactly what that phase provides that you consume:
   rail names, nets with pins>. These names are fixed; do not rename them.

Task: Phase <N> — <name>. Produce subsystems/<slug>/ per the skill's subsystem-design reference.

Scope:
- <slot> — candidates to evaluate: <A>, <B>; decide at Gate A
- <boundary connections>
- Open questions for Gate A: <items, phrased as choices; "the datasheet decides X — don't assume">
- Non-exempt parts (quality is load-bearing): <list + why>

This phase does NOT:
- add <part owned by another subsystem> (one bullet per neighbour)
- do any PCB placement/layout

Process: Gate A (components, with Mount and Basic/Ext columns), Gate B (full BOM + bom-check),
datasheet audit for this subsystem, Gate C (audit results + cost + flagged decisions).
Every LCSC code from parts.py; every pinout quoted from the manufacturer datasheet.
Commit subsystems/<slug>/ on branch <branch> as "Phase <N>: <slug> — design complete, Flux prompt ready".
Do not dispatch to Flux in this session.
```
