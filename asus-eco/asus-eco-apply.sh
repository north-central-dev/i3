#!/usr/bin/env bash
# Run as root. The embedded controller requires a custom fan curve before profile tuning and PPT changes. Check your hardware limits first.

PL1=45          # ppt_pl1_spl  (sustained, W)   G614FR: min 30 / max 120
PL2=65          # ppt_pl2_sppt (burst, W)      G614FR: min 65 / max 162
FPPT=65         # ppt_pl3_fppt (fast burst)  G614FR: min 65 / max 162
EPP="power"     # energy_performance_preference
BOOST=0         # 0 = turbo/boost disabled
PROFILE="Performance"
CPU_FAN_CURVE="30c:15%,40c:20%,50c:30%,55c:35%,60c:45%,65c:60%,75c:85%,80c:100%"
GPU_FAN_CURVE="30c:30%,40c:40%,50c:50%,60c:60%,65c:70%,70c:80%,80c:95%,90c:100%"

ASUSCTL=/usr/bin/asusctl
ATTRS=/sys/class/firmware-attributes/asus-armoury/attributes

log()  { echo "[asus-eco] $*"; }
warn() { echo "[asus-eco] WARN: $*" >&2; }

# 1. Select the Performance fan profile.
"$ASUSCTL" profile set "$PROFILE" >/dev/null 2>&1 \
    || warn "Could not set $PROFILE profile"

# 2. A fan curve controls cooling, not the maximum CPU temperature.
"$ASUSCTL" fan-curve --mod-profile "${PROFILE,,}" --fan cpu --data "$CPU_FAN_CURVE" >/dev/null 2>&1 \
    || warn "Could not apply CPU fan curve"
"$ASUSCTL" fan-curve --mod-profile "${PROFILE,,}" --fan gpu --data "$GPU_FAN_CURVE" >/dev/null 2>&1 \
    || warn "Could not apply GPU fan curve"
"$ASUSCTL" fan-curve --enable-fan-curves true --mod-profile "${PROFILE,,}" >/dev/null 2>&1 \
    || warn "Could not enable custom curve for $PROFILE"

# 3. Enable tuning before changing power limits.
"$ASUSCTL" profile tuning true >/dev/null 2>&1 \
    || warn "Could not enable tuning. Check the custom fan curve."

# 4. Set EPP for all CPU policies.
for p in /sys/devices/system/cpu/cpufreq/policy*; do
    if [ -w "$p/energy_performance_preference" ]; then
        echo "$EPP" > "$p/energy_performance_preference" 2>/dev/null || true
    fi
done

# 5) Turbo / boost OFF
if [ -w /sys/devices/system/cpu/cpufreq/boost ]; then
    echo "$BOOST" > /sys/devices/system/cpu/cpufreq/boost 2>/dev/null || true
fi

# 6. Apply power limits while keeping the Performance profile.
for spec in "ppt_pl1_spl $PL1" "ppt_pl2_sppt $PL2" "ppt_pl3_fppt $FPPT"; do
    attr="${spec% *}"; val="${spec#* }"
    if ! "$ASUSCTL" armoury set "$attr" "$val" >/dev/null 2>&1; then
        warn "Could not apply $attr=$val"
        continue
    fi
    got="$(cat "$ATTRS/$attr/current_value" 2>/dev/null)"
    if [ "$got" = "$val" ]; then
        log "$attr=$val OK"
    else
        warn "$attr is ${got:-?} (expected $val)"
    fi
done

exit 0
