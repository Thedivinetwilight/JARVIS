"""Windows compatibility guards (Mission 016).

These tests do not run on Windows — they simulate the two platform facts that broke JARVIS on
Windows and keep the fixes honest:

* CPython on Windows has no ``resource`` module and no ``os.uname()``, which used to make
  ``jarvis diagnostics`` and ``/v1/diagnostics`` fail outright;
* a redirected stdout on Windows encodes with the ANSI/OEM code page, under which JARVIS's own
  output (`→`, `✓`, `₹`) raised ``UnicodeEncodeError``.

A pass here means the code no longer *requires* those facilities. Real Windows behaviour (paths,
ACLs, console handling) still has to be verified on the target machine; see
``docs/WINDOWS-DEPLOYMENT.md``.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BLOCKER = """
import os, sys
from importlib.abc import MetaPathFinder

BLOCKED = {"resource", "fcntl", "termios", "pwd", "grp", "syslog", "crypt"}


class Blocker(MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in BLOCKED:
            raise ModuleNotFoundError(f"No module named {fullname!r} (simulated Windows)", name=fullname)
        return None


sys.meta_path.insert(0, Blocker())
for name in ("uname", "getloadavg", "geteuid", "getegid", "fork", "setsid", "killpg", "chroot"):
    if hasattr(os, name):
        delattr(os, name)
"""


def _env(home: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({"PYTHONPATH": str(ROOT / "src"), "JARVIS_HOME": str(home),
                "JARVIS_WORKSPACE": str(home / "ws"), "PYTHONIOENCODING": "utf-8"})
    env.pop("JARVIS_NETWORK_ENABLED", None)
    return env


def _run(code: str, home: Path, *, extra_env: dict[str, str] | None = None):
    env = _env(home)
    if extra_env:
        env.update(extra_env)
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                          env=env, cwd=str(ROOT), timeout=120)


def test_diagnostics_runs_without_the_resource_module_or_os_uname(tmp_path):
    """`jarvis diagnostics` must not import `resource` unconditionally (it crashed on Windows)."""
    home = tmp_path / "home"
    assert _run("import jarvis.cli; jarvis.cli.main(['init'])", home).returncode == 0
    result = _run(BLOCKER + "import jarvis.cli; jarvis.cli.main(['diagnostics'])", home)
    assert result.returncode == 0, result.stderr[-2000:]
    payload = json.loads(result.stdout[result.stdout.index("{"):])
    assert payload["health"] in {"ok", "degraded"}             # the CLI summarises health as a string
    # Memory/CPU are reported as unavailable rather than invented on a platform without /proc.
    assert payload["resources"]["rss_mb"] is None or isinstance(payload["resources"]["rss_mb"], float)


def test_resource_guarded_helpers_return_none_instead_of_raising(tmp_path):
    """Without `resource`, memory/CPU come back as None (or from /proc where it still exists)."""
    code = BLOCKER + (
        "import json, sys; sys.path.insert(0, 'src')\n"
        "from jarvis import diagnostics as d\n"
        "print(json.dumps({'resource': d.resource is None, 'rss': d._rss_mb(),\n"
        "                  'threads': d._threads(), 'cpu': d._cpu_seconds()}))\n"
    )
    result = _run(code, tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    payload = json.loads(result.stdout)
    assert payload["resource"] is True
    assert payload["cpu"] is None              # only `resource` can report CPU seconds
    assert payload["rss"] is None or isinstance(payload["rss"], float)


def test_service_endpoint_diagnostics_does_not_500_on_a_posix_less_platform(tmp_path):
    """The dashboard's System view calls /v1/diagnostics; it must not depend on `resource`."""
    code = BLOCKER + (
        "import json\n"
        "from jarvis.config import Settings\n"
        "from jarvis.core import Jarvis\n"
        "from jarvis.diagnostics import diagnose\n"
        "print(json.dumps(diagnose(Jarvis(Settings.load()))))\n"
    )
    result = _run(code, tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]
    payload = json.loads(result.stdout[result.stdout.index("{"):])
    assert payload["health"]["status"] in {"ok", "degraded"}    # diagnose() returns a health object


def test_capabilities_output_survives_a_cp1252_console(tmp_path):
    """`→` in the output must not crash a Windows command whose stdout is redirected to a file."""
    code = (
        "from jarvis.cli import _use_utf8_stdio_on_windows\n"
        "_use_utf8_stdio_on_windows(platform='win32')\n"
        "print('\u2192 \u2713 \u20b9')\n"
    )
    result = _run(code, tmp_path, extra_env={"PYTHONIOENCODING": "cp1252"})
    assert result.returncode == 0, result.stderr[-2000:]
    assert "\u2192" in result.stdout


def test_utf8_stdio_helper_is_a_no_op_off_windows():
    sys.path.insert(0, str(ROOT / "src"))
    try:
        from jarvis.cli import _use_utf8_stdio_on_windows

        before = (sys.stdout.encoding, sys.stdout.errors)
        _use_utf8_stdio_on_windows()
        assert (sys.stdout.encoding, sys.stdout.errors) == before
    finally:
        sys.path.remove(str(ROOT / "src"))


def test_simulated_windows_probe_can_run_the_health_commands(tmp_path):
    """The owner-facing probe (scripts/windows/platform_probe.py) must work on the fixed tree."""
    home = tmp_path / "home"
    env = _env(home)
    init = subprocess.run([sys.executable, "scripts/windows/platform_probe.py", "--", "init"],
                          capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120)
    assert init.returncode == 0, init.stderr[-2000:]
    diagnostics = subprocess.run(
        [sys.executable, "scripts/windows/platform_probe.py", "--", "diagnostics"],
        capture_output=True, text=True, env=env, cwd=str(ROOT), timeout=120)
    assert diagnostics.returncode == 0, diagnostics.stderr[-2000:]
    assert '"health"' in diagnostics.stdout
