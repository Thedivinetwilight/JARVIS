#!/usr/bin/env bash
# Remove a per-user JARVIS install. Data is kept unless --purge is passed.
set -euo pipefail
INSTALL_DIR="${JARVIS_INSTALL_DIR:-$HOME/.local/share/jarvis}"
BIN_DIR="${JARVIS_BIN_DIR:-$HOME/.local/bin}"
HOME_DIR="${JARVIS_HOME:-$HOME/.jarvis}"

say() { printf '%s\n' "$*"; }

say "Stopping a user service if one is installed…"
systemctl --user stop jarvis.service 2>/dev/null || true
systemctl --user disable jarvis.service 2>/dev/null || true

say "Removing the launcher and virtual environment…"
rm -f "$BIN_DIR/jarvis"
rm -rf "$INSTALL_DIR"

if [ "${1:-}" = "--purge" ]; then
  say "Removing data in $HOME_DIR (this cannot be undone)…"
  if [ -d "$HOME_DIR" ]; then
    rm -rf "$HOME_DIR"
  fi
else
  say "Data kept in $HOME_DIR. Run with --purge to remove it, or take a backup first: jarvis backup"
fi

say "Done."
