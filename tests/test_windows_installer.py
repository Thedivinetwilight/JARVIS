"""The cross-platform installer (``scripts/windows/install.py``) must be reviewable before it runs.

The Windows branch cannot execute here — no Windows machine was available — so these tests pin the
things that would be wrong silently: what the launcher contains, where it goes, and that
``--dry-run`` really changes nothing.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "windows" / "install.py"


def _module():
    spec = importlib.util.spec_from_file_location("jarvis_windows_install", INSTALLER)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_windows_launcher_runs_the_venv_interpreter_with_utf8():
    module = _module()
    name, body = module.launcher_text("windows", Path("C:/Users/owner/AppData/Local/JARVIS/venv"))
    assert name == "jarvis.cmd"
    assert "Scripts\\python.exe" in body or "Scripts/python.exe" in body
    assert "-m jarvis %*" in body                  # forwards every argument
    assert "PYTHONUTF8=1" in body                  # cp1252 output must not break commands
    assert body.startswith("@echo off")


def test_posix_launcher_execs_the_venv_python():
    module = _module()
    name, body = module.launcher_text("posix", Path("/home/owner/.local/share/jarvis/venv"))
    assert name == "jarvis"
    assert body.startswith("#!/usr/bin/env bash")
    assert 'exec "/home/owner/.local/share/jarvis/venv/bin/python" -m jarvis "$@"' in body


def test_platform_defaults_point_at_private_locations():
    module = _module()
    windows_install = str(module.default_install_dir("windows"))
    assert "JARVIS" in windows_install and "AppData" in windows_install
    assert str(module.default_install_dir("posix")).endswith("share/jarvis")


def test_dry_run_prints_the_windows_plan_and_creates_nothing(tmp_path):
    target = tmp_path / "app"
    bin_dir = tmp_path / "bin"
    home = tmp_path / "home"
    result = subprocess.run(
        [sys.executable, str(INSTALLER), "--dry-run", "--target-platform", "windows",
         "--install-dir", str(target), "--bin-dir", str(bin_dir), "--home", str(home),
         "--workspace", str(tmp_path / "ws")],
        capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    assert result.returncode == 0, result.stderr[-2000:]
    assert "jarvis.cmd" in result.stdout
    assert "dry run: nothing was created" in result.stdout
    assert not target.exists() and not bin_dir.exists() and not home.exists()


def test_uninstall_dry_run_says_data_is_kept(tmp_path):
    result = subprocess.run(
        [sys.executable, str(INSTALLER), "--uninstall", "--dry-run", "--target-platform", "windows",
         "--install-dir", str(tmp_path / "app"), "--bin-dir", str(tmp_path / "bin"),
         "--home", str(tmp_path / "home")],
        capture_output=True, text=True, timeout=120, cwd=str(ROOT))
    assert result.returncode == 0, result.stderr[-2000:]
    assert "data kept" in result.stdout
    assert (tmp_path / "home").exists() is False       # nothing created, nothing deleted
