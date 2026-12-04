"""Simulated-Windows probe: does JARVIS import and run without POSIX-only facilities?

This is **not** Windows. It reproduces the parts of a Windows CPython installation that matter for
imports and startup:

* the modules that do not exist on Windows (``resource``, ``fcntl``, ``termios``, ``pwd``, ``grp``,
  ``syslog``, ``crypt``) are made unimportable through ``sys.meta_path``;
* the ``os`` functions that do not exist on Windows (``uname``, ``getloadavg``, ``geteuid``,
  ``getegid``, ``fork``, ``setsid``, ``killpg``, ``chroot``) are removed from the ``os`` module;
* ``signal.SIGKILL`` and ``signal.SIGHUP`` are removed from ``signal`` (Windows CPython does not
  define them).

Everything else — the real JARVIS package, the real CLI, a real database — is used unchanged. A
pass here means the code path does not *require* those facilities; it does not prove the code works
on Windows (paths, ACLs, console handling, subprocess semantics and SQLite behaviour cannot be
simulated this way). Treat the result as SIMULATED, and re-run the same commands on the target
machine for the real answer.

Usage::

    python scripts/windows/platform_probe.py --probe-help
    python scripts/windows/platform_probe.py -- diagnostics
    python scripts/windows/platform_probe.py -- up --port 8765
    python scripts/windows/platform_probe.py --diagnostics      # shorthand: --<command>

Each run is a fresh process; the simulation is installed before JARVIS is imported.
"""
from __future__ import annotations

import os
import signal
import sys
from importlib.abc import MetaPathFinder

BLOCKED_MODULES = {"resource", "fcntl", "termios", "pwd", "grp", "syslog", "crypt"}
# NB: os.statvfs is deliberately left in place. Windows has no statvfs, but shutil.disk_usage()
# branches on the platform internally, so removing it here would produce a false failure in code
# that is actually cross-platform. Only functions JARVIS itself calls are removed.
MISSING_OS_FUNCTIONS = ("uname", "getloadavg", "geteuid", "getegid", "fork", "setsid",
                        "killpg", "chroot")
MISSING_SIGNALS = ("SIGKILL", "SIGHUP")


class _PosixBlocker(MetaPathFinder):
    """Refuse to import modules that Windows CPython does not ship."""

    def find_spec(self, fullname, path=None, target=None):  # noqa: D401 - importlib protocol
        root = fullname.split(".")[0]
        if root in BLOCKED_MODULES:
            raise ModuleNotFoundError(f"No module named {fullname!r} (simulated Windows)", name=fullname)
        return None


def simulate_windows() -> dict[str, list[str]]:
    """Install the simulation. Returns what was actually removed, for the record."""
    sys.meta_path.insert(0, _PosixBlocker())
    removed = {"os": [], "signal": []}
    for name in MISSING_OS_FUNCTIONS:
        if hasattr(os, name):
            delattr(os, name)
            removed["os"].append(name)
    for name in MISSING_SIGNALS:
        if hasattr(signal, name):
            delattr(signal, name)
            removed["signal"].append(name)
    return removed


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help", "--probe-help"}:
        print(__doc__)
        return 0
    removed = simulate_windows()
    print(f"[probe] simulated Windows: blocked imports {sorted(BLOCKED_MODULES)}", file=sys.stderr)
    print(f"[probe] removed os.{', os.'.join(removed['os']) or '(none)'}; "
          f"signal.{', signal.'.join(removed['signal']) or '(none)'}", file=sys.stderr)

    from jarvis.cli import main as jarvis_main   # imported *after* the simulation

    # Shorthand: `--diagnostics` means `diagnostics`.
    if argv[0].startswith("--"):
        candidate = argv[0][2:]
        from jarvis.cli import build_parser

        actions = [a for a in build_parser()._subparsers._group_actions
                   if hasattr(a, "choices")][0].choices
        if candidate in actions:
            argv = [candidate, *argv[1:]]

    try:
        jarvis_main(argv)
    except SystemExit as exc:                     # argparse exits by design
        return int(exc.code or 0)
    except BaseException as exc:                  # noqa: BLE001 - the point is to report the failure
        import traceback

        print(f"[probe] FAILED on {' '.join(argv)}: {type(exc).__name__}: {exc}", file=sys.stderr)
        traceback.print_exc()
        return 1
    return 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args and args[0] == "--":
        args = args[1:]
    raise SystemExit(main(args))
