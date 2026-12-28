# Template: Flux dispatch outcome section (append to the subsystem's validation.md)

```markdown
## N. <Phase name> Flux dispatch (YYYY-MM-DD) — outcome

Thread: <url>   Status: done_success | paused (<why>)

| Metric | Pre | Post | Δ | Expected |
|---|---|---|---|---|
| componentCount | | | | |
| netCount | | | | |
| routedTraceCount | | | | 0 |

ACU: own <x> + children <y> (<child names>) = **<total acusSpent>** vs estimate <e>.

As-built designators (Flux renames): | Brief | As-built |
Part identity: every new designator checked with get_components (MPN / LCSC / package) — <result; list approved alternates>.
Nets: boundary nets present with expected endpoints (get_nets) — <result>.
ERC: expected <list> · false positives <list + root cause> · real <list + fix>.
Mid-dispatch corrections (amended in place): <file list>, propagated to: <other prompts>.
Other Flux findings — accepted / deferred (with the phase that owns each deferral): …
Open items: …
```
