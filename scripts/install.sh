#!/usr/bin/env bash
# JARVIS — per-user source installation (Linux, macOS, Termux with Python 3.10+).
#
# What it does, in order:
#   1. checks Python and the source tree;
#   2. creates a private virtual environment under $JARVIS_INSTALL_DIR (default ~/.local/share/jarvis);
#   3. installs this checkout (no runtime dependencies);
#   4. puts a `jarvis` launcher in ~/.local/bin;
#   5. initialises the local database and prints how to start.
#
# It does not touch system packages, does not use sudo, and does not start anything in the background.
# Re-run it to upgrade in place: the previous install is replaced, data is never touched.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
INSTALL_DIR="${JARVIS_INSTALL_DIR:-$HOME/.local/share/jarvis}"
BIN_DIR="${JARVIS_BIN_DIR:-$HOME/.local/bin}"
VENV="$INSTALL_DIR/venv"
PYTHON="${PYTHON:-python3}"

say() { printf '%s\n' "$*"; }
fail() { printf 'error: %s\n' "$*" >&2; exit 1; }

command -v "$PYTHON" >/dev/null 2>&1 || fail "python3 was not found on PATH"
"$PYTHON" - <<'PY' || fail "Python 3.10 or newer is required"
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PY

[ -f "$SRC/pyproject.toml" ] || fail "run this script from a JARVIS checkout (pyproject.toml missing)"
[ -f "$SRC/src/jarvis/ui/index.html" ] || fail "the dashboard assets are missing from this checkout"

say "JARVIS installer"
say "  source      $SRC"
say "  install dir $INSTALL_DIR"
say "  launcher    $BIN_DIR/jarvis"

mkdir -p "$INSTALL_DIR" "$BIN_DIR"
chmod 700 "$INSTALL_DIR"

if [ -d "$VENV" ]; then
  say "  reusing the existing virtual environment (upgrade in place)"
else
  say "  creating the virtual environment"
  "$PYTHON" -m venv "$VENV" || fail "could not create a virtual environment (install python3-venv)"
fi

"$VENV/bin/python" -m pip install --quiet --upgrade pip >/dev/null 2>&1 || true
say "  installing the package"
"$VENV/bin/python" -m pip install --quiet --upgrade "$SRC" || fail "pip install failed"

cat > "$BIN_DIR/jarvis" <<EOF
#!/usr/bin/env bash
exec "$VENV/bin/python" -m jarvis "\$@"
EOF
chmod 755 "$BIN_DIR/jarvis"

say "  initialising the local database"
JARVIS_HOME="${JARVIS_HOME:-$HOME/.jarvis}" "$BIN_DIR/jarvis" init >/dev/null || fail "jarvis init failed"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say ""; say "  NOTE: $BIN_DIR is not on your PATH. Add this line to your shell profile:"; say "        export PATH=\"$BIN_DIR:\$PATH\"" ;;
esac

say ""
say "Installed. Next:"
say "  jarvis up            # start the API + dashboard + proactive runtime (prints a link)"
say "  jarvis diagnostics   # health of every subsystem"
say "  jarvis doctor        # schema, backups and permissions"
say ""
say "Optional voice (install the ones your system provides): espeak-ng / piper, whisper or vosk, arecord."
say "Data lives in ${JARVIS_HOME:-$HOME/.jarvis} (owner-only)."
