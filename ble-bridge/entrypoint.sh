#!/bin/bash
# Start a self-contained D-Bus + bluetoothd inside the container, then run
# the Python bridge. Unraid's host has hci0 but no bluetoothd, so we own
# the whole BlueZ stack here.
#
# Key design decision (from APK analysis): the laser explicitly REFUSES bonded
# devices — the app filters them out via getBondState()==12. So we run
# bluetoothd in fully ephemeral mode (no /var/lib/bluetooth volume) and never
# register a pairing agent. Pairing is poison for this device.
set -euo pipefail

echo "[entrypoint] unblocking bluetooth via rfkill..."
rfkill unblock bluetooth 2>/dev/null || true

echo "[entrypoint] starting dbus-daemon..."
mkdir -p /run/dbus
rm -f /run/dbus/pid
dbus-daemon --system --fork

echo "[entrypoint] starting bluetoothd (ephemeral state)..."
# Ephemeral: clear any state from a previous run inside the container
rm -rf /var/lib/bluetooth/*
/usr/libexec/bluetooth/bluetoothd --experimental --compat &
BLUETOOTHD_PID=$!

# Give it a moment, then bring up hci0
sleep 2

# Power on the adapter. Make it pairable: the laser's screen prompts the
# user to confirm, and if they accept, the laser may initiate a Just-Works
# BLE pair. We auto-accept; the bond goes into ephemeral /var/lib/bluetooth
# and is wiped on next container start, satisfying the app's "unbonded only"
# scan filter on the next restart.
bluetoothctl <<EOF
power on
pairable on
discoverable off
EOF

echo "[entrypoint] starting bt-agent (NoInputNoOutput, auto-accept)..."
bt-agent --capability=NoInputNoOutput &
sleep 1

echo "[entrypoint] hciconfig:"
hciconfig hci0 2>/dev/null || true

# Bring hci0 up explicitly
hciconfig hci0 up 2>/dev/null || true

echo "[entrypoint] launching bridge.py"
exec python /app/bridge.py
