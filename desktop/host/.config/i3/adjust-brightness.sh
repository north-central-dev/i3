#!/usr/bin/env bash

set -euo pipefail

step="${1:-}"
min_brightness="0.01"

if [ -z "$step" ]; then
  exit 1
fi

backlight_device=""
for path in /sys/class/backlight/*; do
  [ -e "$path" ] || continue
  backlight_device="${path##*/}"
  break
done

if command -v brightnessctl >/dev/null 2>&1 && [ -n "$backlight_device" ]; then
  next="$(brightnessctl -m -d "$backlight_device" | awk -F, -v step="$step" -v min_brightness="$min_brightness" '{
    value = ($3 / $5) + step;
    if (value < min_brightness) value = min_brightness;
    if (value > 1.00) value = 1.00;
    printf "%.0f%%", value * 100;
  }')"

  exec brightnessctl -q -d "$backlight_device" set "$next"
fi

display="$(xrandr --current | awk '/ connected primary / {print $1; exit} / connected / && $1 ~ /^eDP/ {print $1; exit}')"

if [ -z "$display" ]; then
  exit 1
fi

current="$(xrandr --verbose --current | awk -v display="$display" '
  $1 == display && $2 == "connected" { in_display=1; next }
  in_display && /^\S/ { in_display=0 }
  in_display && $1 == "Brightness:" { print $2; exit }
')"

if [ -z "$current" ]; then
  exit 1
fi

next="$(awk -v current="$current" -v step="$step" -v min_brightness="$min_brightness" 'BEGIN {
  value = current + step;
  if (value < min_brightness) value = min_brightness;
  if (value > 1.0) value = 1.0;
  printf "%.2f", value;
}')"

exec xrandr --output "$display" --brightness "$next"
