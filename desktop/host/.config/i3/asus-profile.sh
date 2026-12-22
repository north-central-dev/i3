#!/usr/bin/env bash

set -euo pipefail

action="${1:-next}"

case "$action" in
  quiet)
    profile="Quiet"
    ;;
  balanced)
    profile="Balanced"
    ;;
  performance)
    profile="Performance"
    ;;
  next)
    current="$(asusctl profile get 2>/dev/null | tr -d '[:space:]')"
    case "$current" in
      Quiet)
        profile="Balanced"
        ;;
      Balanced)
        profile="Performance"
        ;;
      Performance)
        profile="Quiet"
        ;;
      *)
        profile="Balanced"
        ;;
    esac
    ;;
  *)
    exit 1
    ;;
esac

asusctl profile set "$profile"

if command -v notify-send >/dev/null 2>&1; then
  notify-send "ASUS cooling" "Profile: $profile"
fi
