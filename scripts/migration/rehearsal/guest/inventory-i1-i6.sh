#!/bin/bash
# REHEARSAL ONLY: rows I1-I6 of qualification/inventory-and-rollback.md, one
# line each (so before/after/rollback can be compared row by row).
#   inventory-i1-i6.sh CONFIG_DIR LIVE_SHA D2_SHA
set -uo pipefail
cfg=${1:?} live=${2:?} d2=${3:?}
cd "$cfg" || exit 1
h() { if [ -e "$1" ]; then sha256sum "$1" | cut -c1-64; else echo absent; fi; }
echo "I1 tool.tbl $(h tool.tbl) rows: $(grep -E '^T(4|5|6) ' tool.tbl | tr -s ' ' | tr '\n' '|')"
echo "I2 industry-cam.var $(h industry-cam.var)"
i3=""; for f in *.ini *.hal; do [ -e "$f" ] && i3+="$f=$(h "$f" | cut -c1-12) "; done
vs_d2=$(git diff --quiet "$d2" -- '*.ini' '*.hal' 2>/dev/null && echo "=D2" || echo "differs-from-D2:$(git diff --name-only "$d2" -- '*.ini' '*.hal' 2>&1 | tr '\n' ',')")
if git cat-file -e "$live^{commit}" 2>/dev/null && git cat-file -e "$d2^{commit}" 2>/dev/null; then
    vs_live=$(git diff --name-only "$live" "$d2" -- '*.ini' '*.hal' | tr '\n' ',')
else vs_live="n/a (commit not in this checkout)"; fi
echo "I3 $i3| worktree $vs_d2 | live..D2 changes: ${vs_live:-none}"
st=$(git status --porcelain); rc=$?
echo "I4 HEAD $(git rev-parse HEAD) status-exit $rc status: $(printf '%s' "$st" | tr '\n' '|') tool.tbl $(h tool.tbl)"
i5=""; for f in scripts/xvernier/*.ngc .tool_tab_settings.json commissioning_state.json; do [ -e "$f" ] && i5+="$f=$(h "$f" | cut -c1-12) "; done
echo "I5 ${i5:-none}"
echo "I6 7i96s_7i85sd.bin $(h "$HOME/7i96s_7i85sd.bin")"
