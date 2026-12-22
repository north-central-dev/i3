#!/usr/bin/env bash
set -euo pipefail

profile="${1:?usage: power-profile.sh power-saver|balanced|performance}"
case "$profile" in
  power-saver|balanced|performance) ;;
  *) exit 1 ;;
esac

if ! error="$(powerprofilesctl set "$profile" 2>&1)"; then
  if command -v notify-send >/dev/null 2>&1; then
    notify-send --urgency=critical "System power profile" \
      "Could not apply $profile. Check power-profiles-daemon and CPU boost settings."
  fi
  printf '%s\n' "$error" >&2
  exit 1
fi

if command -v notify-send >/dev/null 2>&1; then
  notify-send "System power profile" "Profile: $profile"
fi
