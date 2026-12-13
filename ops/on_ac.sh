#!/bin/bash
# Exit 0 when the machine runs on AC power (or has no battery), 1 on battery. Keeps scheduled jobs off the battery.
# HARNESS_BATTERY_GUARD=0 disables the guard (always exit 0). macOS: pmset. Linux: /sys/class/power_supply.
[ "${HARNESS_BATTERY_GUARD:-1}" = "0" ] && exit 0
[ -n "${ON_AC_CMD:-}" ] && { /bin/sh -c "$ON_AC_CMD"; exit $?; }   # test seam: replaces the probe
if command -v pmset >/dev/null 2>&1; then
  pmset -g ps | head -1 | grep -q "AC Power"
elif ls /sys/class/power_supply/AC*/online /sys/class/power_supply/ADP*/online >/dev/null 2>&1; then
  cat /sys/class/power_supply/AC*/online /sys/class/power_supply/ADP*/online 2>/dev/null | grep -q 1
else
  exit 0  # no power information: assume a desktop on AC
fi
