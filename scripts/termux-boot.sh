#!/usr/bin/env bash
# Start JARVIS at Termux boot with termux-services (runit).
#
#   pkg install termux-services
#   mkdir -p ~/.termux/service/jarvis
#   cp scripts/termux-boot.sh ~/.termux/service/jarvis/run
#   chmod +x ~/.termux/service/jarvis/run
#
# Termux keeps the process alive while the device is awake; Android may still kill it under memory
# pressure. Check `jarvis diagnostics` after a restart instead of assuming it kept running.
exec jarvis up --port 8765 --interval 30
