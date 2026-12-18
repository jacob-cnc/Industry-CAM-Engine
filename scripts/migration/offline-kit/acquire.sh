#!/bin/bash
# Inside the disposable debian:trixie build container only (build-kit.sh starts
# it). Bootstraps Python and the CA store from Debian, then hands over to
# kit_build.py. /src is the Industry CAM checkout (read-only), /mill the vetted
# mill checkout (read-only), /out the output parent.
set -euo pipefail
[ -f /.dockerenv ] || { echo "acquire.sh: not in a container, refusing" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive
rm -f /etc/apt/apt.conf.d/docker-*
for attempt in 1 2 3 4; do
    apt-get -q update && apt-get -q install -y --no-install-recommends python3 python3-pip ca-certificates && break
    [ "$attempt" = 4 ] && exit 1
    sleep $((attempt * 15))
done
exec python3 -I /src/scripts/migration/offline-kit/kit_build.py \
    --repo-root /src --mill-dir /mill --out /out/kit \
    --source-commit "${KIT_SOURCE_COMMIT:-unknown} (image ${KIT_IMAGE_DIGEST:-unknown})"
