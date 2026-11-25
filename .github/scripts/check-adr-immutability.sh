#!/usr/bin/env bash
# Fail if a PR edits the body of an ADR that is already Accepted (or
# Superseded) on the base branch.  See Docs/adr/README.md § "Numbering and
# lifecycle".  The only lines that may change are the Status line and the
# PR link line; a changed decision is a new ADR with `Supersedes: NNNN`.
#
# Usage: check-adr-immutability.sh [BASE_REF]   (default: origin/preview)
# Compares the merge base of BASE_REF and HEAD against HEAD.
set -euo pipefail

base_ref=${1:-origin/preview}
base=$(git merge-base "$base_ref" HEAD)

# Status / PR metadata lines, plain (`- Status:`) or bold (`- **Status:**`).
meta='^[[:space:]]*[-*][[:space:]]+(\*\*)?(Status|PR)(\*\*)?:'

fail=0
while IFS= read -r f; do
  case $f in Docs/adr/0000-*) continue ;; esac
  old=$(git show "$base:$f")
  # Proposed ADRs are still open for editing.
  if ! grep -Eq "$meta" <<<"$old" ||
     grep -E "$meta" <<<"$old" | grep -q 'Status.*Proposed'; then
    continue
  fi
  if ! new=$(git show "HEAD:$f" 2>/dev/null); then
    echo "::error file=$f::Accepted ADR deleted or renamed: $f"
    fail=1
    continue
  fi
  if [[ $(grep -Ec "$meta" <<<"$old") != $(grep -Ec "$meta" <<<"$new") ]] ||
     ! diff -q <(grep -Ev "$meta" <<<"$old") <(grep -Ev "$meta" <<<"$new") >/dev/null; then
    echo "::error file=$f::Accepted ADR body changed: $f." \
         "Only the Status and PR lines may change; write a new ADR with 'Supersedes: NNNN' instead."
    diff -u --label "$base:$f" --label "HEAD:$f" <(echo "$old") <(echo "$new") || true
    fail=1
  fi
done < <(git ls-tree -r --name-only "$base" -- Docs/adr/ | grep -E '^Docs/adr/[0-9]{4}-[^/]*\.md$')

if (( fail )); then exit 1; fi
echo "ADR immutability check passed (base $base)."
