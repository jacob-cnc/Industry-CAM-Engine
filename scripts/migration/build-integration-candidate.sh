#!/bin/bash
# Rebuild the combined Trixie integration candidate from pinned commits and
# prove the result is the published branch's tree. Disposable: it works in a
# temporary detached worktree and never moves, rebases or pushes any branch.
#
#   scripts/migration/build-integration-candidate.sh            # verify
#   KEEP=1 scripts/migration/build-integration-candidate.sh     # keep the worktree
#
# Recipe and reasoning: docs/migration/integration-candidate.md. Each input is a
# commit, not a branch name, so a later push to a source branch cannot change
# what this builds. Exit 0 only if the rebuilt tree equals EXPECT_TREE.
set -euo pipefail

BASE=6a22c79       # gate/2026-12-16 (signed packet branch; base, unchanged)
Z1=d229465         # claude/debug-campaign (Z1)
MAIN=b8b5381       # main at the time of construction
GEOM=956cd8a       # claude/comp-zero-length-moves = #58 <- #60 <- #62 <- #63
RESOLVED_MAIN=6b5d7c9    # candidate commit holding the DEPLOYMENT.md resolution
RESOLVED_GEOM=ee1b61e    # candidate commit holding the comp_contour.py resolution
FOLLOW_UPS=(9d0ecd6 61cdc2c e1e5c74 141321d 50e5792 32751af 5c598a3 508600e 4bc6765 ffaa48f 5f2fc68 da9f982 962be57 0ac4c9b)  # tests + fixes, in order
EXPECT_COMMIT=0ac4c9b    # last code commit of the candidate

cd "$(git rev-parse --show-toplevel)"
for c in $BASE $Z1 $MAIN $GEOM $RESOLVED_MAIN $RESOLVED_GEOM "${FOLLOW_UPS[@]}"; do
    git cat-file -e "$c^{commit}" 2>/dev/null || { echo "missing commit $c: git fetch origin first" >&2; exit 2; }
done
EXPECT_TREE=$(git rev-parse "$EXPECT_COMMIT^{tree}")

WT=$(mktemp -d /tmp/cam-candidate.XXXXXX)
cleanup() { [ "${KEEP:-0}" = 1 ] && { echo "worktree kept: $WT"; return; }; git worktree remove --force "$WT" >/dev/null 2>&1 || true; }
trap cleanup EXIT
git worktree add -q --detach "$WT" "$BASE"
G() { git -C "$WT" -c user.name=candidate -c user.email=candidate@localhost "$@"; }

G merge -q --no-ff --no-edit "$Z1"                         # clean
G merge -q --no-ff --no-edit "$MAIN" >/dev/null 2>&1 || true
[ "$(G diff --name-only --diff-filter=U)" = "docs/DEPLOYMENT.md" ] || { echo "unexpected conflicts merging main" >&2; exit 1; }
G checkout "$RESOLVED_MAIN" -- docs/DEPLOYMENT.md && G commit -q --no-edit
G merge -q --no-ff --no-edit "$GEOM" >/dev/null 2>&1 || true
[ "$(G diff --name-only --diff-filter=U)" = "planners/comp_contour.py" ] || { echo "unexpected conflicts merging the geometry stack" >&2; exit 1; }
G checkout "$RESOLVED_GEOM" -- planners/comp_contour.py && G commit -q --no-edit
for c in "${FOLLOW_UPS[@]}"; do G cherry-pick "$c" >/dev/null; done

GOT=$(G rev-parse HEAD^{tree})
if [ "$GOT" = "$EXPECT_TREE" ]; then
    echo "OK: rebuilt tree $GOT == $EXPECT_COMMIT"
else
    echo "MISMATCH: rebuilt $GOT, candidate $EXPECT_COMMIT has $EXPECT_TREE" >&2
    exit 1
fi
