# 0045. Retire the role agents, keep test-first

- Status: Proposed
- Date: 2026-12-22
- Supersedes: 0027, in part: the fixed planner → test-designer →
  implementer → reviewer sequence and Decision rule 3
- PR: (filled in at merge)

ADR-0027 sends every implementation issue through four role agents.  Their
definitions live on one developer's machine, so nobody else can read or
follow them, and most of what they say is project rules that any agent or
contributor needs.  We retire `liver-planner`, `liver-test-designer`,
`liver-implementer` and `liver-retroist`, and keep their useful checklists
in `AGENTS.md`.  `liver-reviewer` stays, because a reader who did not write
the change is worth having.

The rest of ADR-0027 stands: the test comes first, it pins the specific
invariant, and the review checks both.

## Conformance

`AGENTS.md` § Tests; the review still checks that the test commit comes
before the implementation commit (ADR-0027 rule 4).
