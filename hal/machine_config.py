"""Which LinuxCNC configuration (INI + tool table) the GUI trusts (audit 1.4).

Online (LinuxCNC running) the answer is the INI LinuxCNC was started with -
INI_FILE_NAME, else linuxcnc.stat().ini_filename - and that INI's [EMCIO]
TOOL_TABLE, relative to the INI's folder. This is the ONE copy of that lookup:
the Tools tab's live table (gui/tools_tab.py _live_table_path), the threading
limits, preview, cycle time and the gouge / rapid check all use it. If either can't be read
the config carries a `problem` and the caller fails closed (threading refused)
or says the result is unavailable (preview, cycle time). There is no fallback
to the checkout's files while online.

Offline (no LinuxCNC: the dev PC and CI) it is the checkout's industry-cam.ini
and tool.tbl, as before, and `note()` says so.

Read-only: nothing here commands the controller or writes a file.
"""

import configparser
import os
from dataclasses import dataclass

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_INI = os.path.join(REPO, "industry-cam.ini")
REPO_TOOL_TABLE = os.path.join(REPO, "tool.tbl")

OFFLINE_NOTE = "Offline: using the repo industry-cam.ini / tool.tbl"


@dataclass(frozen=True)
class MachineConfig:
    online: bool
    ini_path: str
    tool_table_path: str
    source: str             # where ini_path came from
    problem: str = ""       # online only: why the active config can't be used

    @property
    def usable(self) -> bool:
        return not self.problem

    def note(self) -> str:
        """One line for the operator: which files the checks / preview read."""
        if not self.online:
            return OFFLINE_NOTE
        if self.problem:
            return f"LinuxCNC is running but its active configuration can't be read: {self.problem}"
        return (f"Online: using LinuxCNC's active INI {self.ini_path} ({self.source}) "
                f"and tool table {self.tool_table_path}")


def _tool_table_entry(ini: str) -> str:
    """[EMCIO] TOOL_TABLE as LinuxCNC reads it: its own INI reader
    (linuxcnc.ini) where the bindings are installed - always on the lathe -
    else configparser (tests, a dev PC with INI_FILE_NAME set)."""
    try:
        import linuxcnc
    except ImportError:
        linuxcnc = None
    if linuxcnc is not None:
        return (linuxcnc.ini(ini).find("EMCIO", "TOOL_TABLE") or "").strip()
    cp = configparser.ConfigParser(strict=False, interpolation=None,
                                   inline_comment_prefixes=("#", ";"))
    cp.optionxform = str
    with open(ini) as fh:
        cp.read_string(fh.read())
    return cp.get("EMCIO", "TOOL_TABLE").strip()


def _offline() -> MachineConfig:
    return MachineConfig(False, REPO_INI, REPO_TOOL_TABLE, "repo checkout (offline)")


def resolve(stat=None, env=None) -> MachineConfig:
    """MachineConfig from a polled linuxcnc.stat (None = LinuxCNC not running)
    and the environment. INI_FILE_NAME alone also means online: LinuxCNC sets
    it for the GUI it launches."""
    env = os.environ if env is None else env
    env_ini = env.get("INI_FILE_NAME") or ""
    if stat is None and not env_ini:
        return _offline()
    if env_ini:
        ini, source = env_ini, "INI_FILE_NAME"
    else:
        ini, source = getattr(stat, "ini_filename", "") or "", "linuxcnc.stat().ini_filename"

    def broken(why: str) -> MachineConfig:
        return MachineConfig(True, ini, "", source, why)

    if not ini:
        return broken("LinuxCNC did not report its INI file")
    if not os.path.isfile(ini):
        return broken(f"the active INI {ini} ({source}) is not a readable file")
    try:
        table = _tool_table_entry(ini)
    except Exception as exc:                    # any reader failure: fail closed
        return broken(f"can't read [EMCIO] TOOL_TABLE from the active INI {ini}: {exc}")
    if not table:
        return broken(f"the active INI {ini} has an empty [EMCIO] TOOL_TABLE")
    table = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(ini)),
                                          os.path.expanduser(table)))
    if not os.path.isfile(table):
        return broken(f"the active tool table {table} (from {ini}) is not a readable file")
    return MachineConfig(True, os.path.abspath(ini), table, source)


def active_machine_config() -> MachineConfig:
    """Probe LinuxCNC (read-only stat poll) and resolve the configuration."""
    stat = None
    try:
        import linuxcnc
    except ImportError:
        linuxcnc = None
    if linuxcnc is not None:
        try:
            stat = linuxcnc.stat()
            # The channel constructs with no controller running; poll() proves
            # LinuxCNC is up (same test as the Tools tab).
            stat.poll()
        except Exception:                       # linuxcnc.error: not running
            stat = None
    return resolve(stat)
