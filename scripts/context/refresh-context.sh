#!/usr/bin/env bash
# Refresh docs/context/ from this machine and from the vendors.
#
# Run it on the lathe PC. The man pages are rendered from the LinuxCNC that is
# INSTALLED HERE, which is the point: they describe the version this machine
# runs, not whatever is newest upstream. The header of each file records that
# version, so a page captured under 2.9.6 is not mistaken for 2.9.10 after the
# migration. Re-run this after any LinuxCNC upgrade and commit the diff - that
# diff is itself evidence of what changed under us.
#
# Read-only with respect to the machine. Writes only inside docs/context/.
set -euo pipefail

cd "$(dirname "$0")/../.."
OUT="docs/context"
[ -d "$OUT" ] || { echo "run from the repository: $OUT not found" >&2; exit 1; }

LINUXCNC_VER="$(dpkg-query -W -f='${Version}' linuxcnc-uspace 2>/dev/null || echo 'not installed')"
MESAFLASH_VER="$(dpkg-query -W -f='${Version}' mesaflash 2>/dev/null || echo 'not installed')"
STAMP="$(date -Is)"

render() {        # render <section> <page> <note>
    local sec="$1" page="$2" note="$3" dest="$OUT/linuxcnc/$2.$1.txt" ver="$LINUXCNC_VER"
    [ "$sec" = 1 ] && [ "$page" = mesaflash ] && ver="$MESAFLASH_VER"
    if ! man -w "$sec" "$page" >/dev/null 2>&1; then
        echo "  MISSING man $sec $page - not installed, skipping" >&2
        return 0
    fi
    {
        echo "# man $sec $page - rendered copy, DO NOT EDIT"
        echo "# Source package version on the lathe PC: $ver"
        echo "# Rendered: $STAMP by scripts/context/refresh-context.sh"
        echo "# Why it is here: $note"
        echo "# Regenerate with: man $sec $page | col -b"
        echo
        MANWIDTH=80 man "$sec" "$page" | col -b
    } > "$dest"
    printf '  %-28s %s\n' "$page($sec)" "$(wc -l < "$dest") lines"
}

echo "LinuxCNC man pages (installed version $LINUXCNC_VER)"
render 9 hostmot2    'sserial_port_0 mode digits, config string, pin naming. The source of the 0-is-mode-0 / x-disables rule.'
render 9 hm2_eth     'the Ethernet board driver this machine loads for the 7i96s.'
render 9 encoder     'counts, scale, index. Read with machine-facts.md before touching any encoder number.'
render 9 stepgen     'step/dir generation. The stepgen/joint numbering here is REVERSED - see machine-facts.md.'
render 9 motion      'which pins COMMAND motion. jog-counts live here; this is the feedback-vs-command distinction.'
render 9 estop_latch 'the E-stop latch component and its watchdog pin, which is NOT the Mesa watchdog.'
render 9 mux_generic 'mux-gen.00/.01 select MPG counts vs compound-slide counts in industry-cam.hal.'
render 9 pid         'the per-joint loops and DEADBAND/FF1 meanings.'
render 1 mesaflash   '--readhmid vs --sserial vs --verify report DIFFERENT things. Do not treat one as the other.'
render 1 halcompile  'xvernier.so must be rebuilt with halcompile --install; it is owned by no package.'

echo
echo "Mesa vendor manuals"
# mesanet.com answers a path that does not exist with its frameset HOMEPAGE and
# HTTP 200, so curl -f reports success and you get a 4 KB HTML file named .pdf.
# That is the same failure shape as the dd/gzip pipeline in migration phase 1.3:
# a zero exit status on a tool that did not do the job. Check the magic bytes.
fetch() {         # fetch <url> <dest>
    local url="$1" dest="$OUT/mesa/$2"
    if ! curl -fsS --max-time 60 -o "$dest.tmp" "$url"; then
        rm -f -- "$dest.tmp"
        echo "  FAILED $2 (transfer) - keeping any existing copy" >&2
        return 0
    fi
    if [ "$(head -c 4 "$dest.tmp")" != "%PDF" ]; then
        echo "  FAILED $2 - server returned $(file -b --mime-type "$dest.tmp"), not a PDF." >&2
        echo "           The URL is probably wrong; mesanet serves its homepage for those." >&2
        rm -f -- "$dest.tmp"
        return 0
    fi
    mv -- "$dest.tmp" "$dest"
    printf '  %-28s %s, %s\n' "$2" "$(du -h "$dest" | cut -f1)" \
        "$(pdfinfo "$dest" 2>/dev/null | awk '/^Pages:/{print $2" pages"}' || echo 'pages unknown')"
}
# Both live under /pdf/parallel/ - including the Ethernet cards. Do not "correct"
# 7i96s to /pdf/ethernet/: that path 200s with HTML.
fetch http://www.mesanet.com/pdf/parallel/7i96sman.pdf 7i96s-manual.pdf
fetch http://www.mesanet.com/pdf/parallel/7i85sman.pdf 7i85s-manual.pdf

echo
echo "Checksums"
( cd "$OUT" && find linuxcnc mesa -type f \( -name '*.txt' -o -name '*.pdf' \) \
    | sort | xargs sha256sum > SHA256SUMS )
echo "  $(wc -l < "$OUT/SHA256SUMS") files recorded in $OUT/SHA256SUMS"
echo
echo "Done. Commit the diff; a changed man page means the platform moved."
