# Architecture Decision Records (ADRs)

This directory holds the durable architectural decisions made for
Slicer-Liver.  Each ADR records **one decision** and *why* it was made, in
a paragraph or three.  See `0000-template.md`.

## When to write an ADR

Write one when **any** of the following is true:

- The decision is architectural (affects > 1 module or MRML node).
- There was a real alternative you rejected — capturing *why* saves future
  re-deliberation.
- The decision encodes a constraint a future contributor would not be able
  to infer from the code (a regulatory requirement, a Slicer/VTK quirk, a
  performance ceiling, a clinical workflow assumption).
- A reviewer (human or `/slicer-review`) keeps re-asking the same question
  across PRs — that question deserves an ADR answer.

Do **not** write one for: routine refactors, bug fixes, style changes, or
choices that are obvious from reading the resulting code.

## Format

Title, then `Status` / `Date` / `Supersedes` (only if it does) / `PR`
lines, then one paragraph (three at most): what forces us, what we
decided, why.  Two optional sections: **Rejected alternatives** (only when
someone would otherwise propose it again) and a one-line **Conformance**
(test name, grep pattern or CI job that shows the decision is honoured).

Design detail — diagrams, state machines, schemas, APIs — goes in
`Docs/design/` (per ADR-0039 §7) and is linked from the ADR.  That material may
evolve; the decision record does not.

ADRs written before this format (0001–0040) are long-form and stay as
they are.

## Numbering and lifecycle

- ADRs are numbered sequentially: `NNNN-kebab-case-title.md`.  Never
  renumber; the number is part of the ADR's permanent identity.
- Status starts as `Proposed` and becomes `Accepted` on merge.
- **Accepted ADRs are immutable.**  After merge the only permitted edits
  are the Status line (`Superseded by NNNN`) and filling in the PR link.
  No amendments, re-baselines or appended "Correction" sections.
- A changed decision is a **new** ADR with `Supersedes: NNNN`, in the same
  PR that flips the old ADR's Status to `Superseded by NNNN`.
- CI enforces this: `.github/scripts/check-adr-immutability.sh` fails a PR
  that changes any other line of an ADR that is Accepted on the base
  branch.

## How `/slicer-review` uses these

The `/slicer-review` command reads every ADR with status `Accepted` into the
review context and grades the PR against its Conformance line.  A PR that
contradicts an Accepted ADR receives a **blocking** comment.  If the PR
intentionally changes the decision, it must add a superseding ADR as above.

## Authoring

```sh
# Find the next ADR number
next=$(ls Docs/adr/[0-9][0-9][0-9][0-9]-*.md 2>/dev/null \
       | sed -E 's|.*/([0-9]{4})-.*|\1|' \
       | sort -n | tail -1)
n=$(printf '%04d' $(( ${next:-0} + 1 )))
cp Docs/adr/0000-template.md Docs/adr/${n}-<title>.md
```

Fill it in with Status `Proposed` and open a PR.  On merge, set Status to
`Accepted` and fill in the PR link.
