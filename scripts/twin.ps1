# Windows twin of the lathe's Python runtime (owner, 2026-12-09).
#
# The lathe runs Debian's Python 3.11 with the packages pinned in
# requirements-lathe.txt plus Debian's PyQt5 5.15.9. This script builds the same
# set on Windows with uv (no admin rights), then runs pytest the way
# scripts/run_tests.sh does on the lathe: offscreen Qt at 96 DPI.
#
# It is a quick local check, not the evidence of record. The lathe-twin CI
# workflow (Debian 12 container with LinuxCNC's rs274) is. Known differences:
#   * no rs274: its tests skip, and Generate fails closed, so tests that need a
#     generated program fail here;
#   * Qt 5.15.2 from the PyQt5 wheel instead of Debian's 5.15.8, Windows fonts;
#   * the Linux-only runtime checks (tests/test_runtime_env.py) skip.
# Because of that, a run is compared with a saved list of the failures expected
# on this twin (test id + normalized failure message). A new failure, or an
# expected one that now fails with a different message, fails the run.
#
#   scripts\twin.ps1 -Setup                 # build or refresh the venv
#   scripts\twin.ps1                        # whole suite, compared with the baseline
#   scripts\twin.ps1 tests\unit -x          # any pytest arguments
#   scripts\twin.ps1 -SaveBaseline          # whole suite; save its failures as the baseline
#
# The venv, the last run and the baseline live outside the repo, in
# $env:LATHE_TWIN_HOME (default %USERPROFILE%\workspace\lathe-twin).

# Plain $args (no param block) so pytest options such as -x or -k pass through.
$Setup = $args -contains '-Setup'
$SaveBaseline = $args -contains '-SaveBaseline'
$PytestArgs = @($args | Where-Object { $_ -notin @('-Setup', '-SaveBaseline') })
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$twin = if ($env:LATHE_TWIN_HOME) { $env:LATHE_TWIN_HOME } else { Join-Path $env:USERPROFILE 'workspace\lathe-twin' }
$py = Join-Path $twin '.venv\Scripts\python.exe'
$junit = Join-Path $twin 'last-run.xml'
# v2: test id + fingerprint of the failure message (twin_compare.py).
$baseline = Join-Path $twin 'known-failures-v2.txt'

if ($Setup) {
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        throw 'uv is required: https://docs.astral.sh/uv/getting-started/installation/'
    }
    New-Item -ItemType Directory -Force -Path $twin | Out-Null
    uv python install 3.11
    if (-not (Test-Path $py)) { uv venv (Join-Path $twin '.venv') --python 3.11 }
    # PyQt5 comes from apt on the lathe (python3-pyqt5 5.15.9), so it is not in
    # requirements-lathe.txt; pin the same version here.
    $env:UV_LINK_MODE = 'copy'
    uv pip install --python $py -r (Join-Path $repo 'requirements-lathe.txt') 'PyQt5==5.15.9' --only-binary ':all:'
    & $py -c "import build123d, OCP, shapely; from PyQt5.QtCore import PYQT_VERSION_STR; print('lathe twin ready: PyQt5', PYQT_VERSION_STR)"
    exit $LASTEXITCODE
}

if (-not (Test-Path $py)) { throw "No twin venv at $twin. Run: scripts\twin.ps1 -Setup" }
$whole = $PytestArgs.Count -eq 0
if ($whole) { $PytestArgs = @('tests') }
if ($SaveBaseline -and -not $whole) { throw '-SaveBaseline needs the whole suite (no pytest arguments).' }

$env:QT_QPA_PLATFORM = 'offscreen'
$env:QT_FONT_DPI = '96'
$env:PYTHONUTF8 = '1'
Remove-Item Env:PYTHONPATH, Env:PYTHONHOME -ErrorAction SilentlyContinue
Push-Location $repo
try {
    & $py -m pytest -q -p no:cacheprovider -rf "--junitxml=$junit" @PytestArgs
    $pytestExit = $LASTEXITCODE
} finally {
    Pop-Location
}
if ($pytestExit -notin @(0, 1)) { exit $pytestExit }   # interrupted, usage or collection error

# Compare the failures with the twin baseline (scripts/twin_compare.py).
& $py (Join-Path $PSScriptRoot 'twin_compare.py') $junit $baseline ([int]$SaveBaseline) ([int]$whole)
exit $LASTEXITCODE
