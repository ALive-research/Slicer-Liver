# Instructions for coding agents

These add to [CONTRIBUTING.md](CONTRIBUTING.md) (setup, branches, commit
messages) and to the working agreements in
[ADR-0039](Docs/adr/0039-ai-assisted-development-working-agreements.md)
(PR size, test integrity, attribution, what an agent may do alone).  Read
both first; nothing they say is repeated here.

## Before writing code

- Read the ADRs in `Docs/adr/` and the diagrams in `Docs/architecture/` that
  the change touches.  If the plan contradicts an Accepted ADR, stop and
  say so; a changed decision is a new ADR.
- Check what the plan says about existing code against the code itself, and
  report contradictions.
- For each v1 component the change touches, decide openly: port it, or
  rewrite it with invariant tests first
  ([ADR-0003](Docs/adr/0003-testability-invariant.md)).
- Check the milestone.  Say so if the work belongs to a later one than the
  one still open.
- No per-module displayable managers: use LayerDM pipelines
  ([ADR-0013](Docs/adr/0013-layerdm-pipeline-pattern.md) §5,
  [ADR-0032](Docs/adr/0032-v2-interaction-via-layerdm-pipeline-seam.md)).
- New MRML classes have no `Liver` prefix
  ([ADR-0025](Docs/adr/0025-locator-architecture.md)).

## Tests

- Write the test first, and see it fail for the right reason before writing
  the code ([ADR-0027](Docs/adr/0027-invariant-test-first-v2-implementation.md)).
- Take the invariants from the Decision, Consequences and Conformance
  sections of the ADRs, and name the ADR section in the test.
- Reuse the existing test layout, and register every new test in the
  `CMakeLists.txt` next to it:
  - `LiverResections/Algorithm/Testing/`: algorithms only, never linked to MRML
  - `LiverResections/MRML/Testing/`: MRML node contracts
  - `<Module>/Testing/`: one module
  - `Testing/`: shared Python tests and workflows

## Before asking for review

- Run `pre-commit run --all-files` and the tests of the modules you touched.
  CI is the safety net, not the first check.
- If the plan turns out to be wrong, stop and report it.  Do not widen the
  scope or tidy code nearby.
- Code comments cite ADR sections or class names, never PR or issue numbers.
- Code and PR text stay platform-neutral: no paths or package managers of
  your own machine.
