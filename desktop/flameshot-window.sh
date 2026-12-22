#!/usr/bin/env bash
set -euo pipefail

# Match the active-window capture utility used in the host's i3 dotfiles.
window=$(xdotool getactivewindow)
while IFS='=' read -r key value; do
  case "$key" in
    X) x=$value ;;
    Y) y=$value ;;
    WIDTH) width=$value ;;
    HEIGHT) height=$value ;;
  esac
done < <(xdotool getwindowgeometry --shell "$window")

printf -v region '%sx%s%+d%+d' "$width" "$height" "$x" "$y"
exec flameshot gui --clipboard --region "$region"
