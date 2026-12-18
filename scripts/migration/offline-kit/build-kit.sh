#!/bin/bash
# Build the lathe's offline Debian 13 installation kit in a disposable
# debian:trixie container. Runs on any Linux host with Docker and network
# access (a GitHub runner, a workstation). NEVER on the lathe PC.
#
#   scripts/migration/offline-kit/build-kit.sh OUT_PARENT MILL_REPO_DIR
#
# OUT_PARENT    empty or new directory; the kit is written to OUT_PARENT/kit and
#               its root digest to OUT_PARENT/kit.ROOT-DIGEST
# MILL_REPO_DIR a checkout of Mach3-to-LinuxCNC at the commit kit-spec.json
#               names; only the LinuxCNC key and 2.9.10 debs are read from it,
#               each by digest.
#
# Exit 0 only when the kit is complete. A failed build leaves OUT_PARENT/kit
# without SHA256SUMS, which verify_kit.py rejects.
set -euo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/../../.." && pwd)
out=${1:?usage: build-kit.sh OUT_PARENT MILL_REPO_DIR}
mill=${2:?usage: build-kit.sh OUT_PARENT MILL_REPO_DIR}
image=${KIT_IMAGE:-debian:trixie}

mkdir -p "$out"
out=$(cd "$out" && pwd)
mill=$(cd "$mill" && pwd)
if [ -e "$out/kit" ]; then
    echo "build-kit: $out/kit already exists; use a new directory" >&2
    exit 1
fi

want=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["third_party"]["linuxcnc"]["mill_repo"]["commit"])' "$here/kit-spec.json")
have=$(git -C "$mill" rev-parse HEAD)
if [ "$have" != "$want" ]; then
    echo "build-kit: mill checkout is at $have, kit-spec.json names $want" >&2
    exit 1
fi

commit=$(git -C "$repo" rev-parse HEAD)
dirty=$(git -C "$repo" status --porcelain -- scripts/migration/offline-kit requirements-lathe-trixie.txt docs/migration | head -1)
if [ -n "$dirty" ]; then
    commit="$commit+dirty"
    echo "build-kit: WARNING kit inputs have uncommitted changes; KIT-INFO will say +dirty" >&2
fi

docker pull -q "$image" >/dev/null
digest=$(docker image inspect --format '{{index .RepoDigests 0}}' "$image")
echo "build-kit: image $digest, source $commit"

docker run --rm \
    -v "$repo:/src:ro" -v "$mill:/mill:ro" -v "$out:/out" \
    -e KIT_SOURCE_COMMIT="$commit" -e KIT_IMAGE_DIGEST="$digest" \
    "$image" bash /src/scripts/migration/offline-kit/acquire.sh

echo "build-kit: root digest $(cat "$out/kit.ROOT-DIGEST")"
