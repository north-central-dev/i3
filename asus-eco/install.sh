#!/usr/bin/env bash
# Run with sudo on supported ASUS hardware with asusd, asusctl and asus-armoury.
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "ERROR: root required -> sudo bash install.sh" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"

echo ">> 1/6 Disabling power-profiles-daemon to avoid conflicts with asusd"
systemctl disable --now power-profiles-daemon.service 2>/dev/null || true

echo ">> 2/6 Configuring asusd: Performance profile with independent EPP"
bak="/etc/asusd/asusd.ron.bak.$(date +%Y%m%d-%H%M%S)"
cp -a /etc/asusd/asusd.ron "$bak"
sed -i \
  -e 's/^\(\s*platform_profile_linked_epp:\s*\).*/\1false,/' \
  -e 's/^\(\s*change_platform_profile_on_ac:\s*\).*/\1true,/' \
  -e 's/^\(\s*platform_profile_on_ac:\s*\).*/\1Performance,/' \
  -e 's/^\(\s*change_platform_profile_on_battery:\s*\).*/\1true,/' \
  -e 's/^\(\s*platform_profile_on_battery:\s*\).*/\1Performance,/' \
  /etc/asusd/asusd.ron
echo "   backup: $bak"

echo ">> 3/6 Installing /usr/local/bin/asus-eco-apply.sh"
install -m 0755 "$HERE/asus-eco-apply.sh" /usr/local/bin/asus-eco-apply.sh

echo ">> 4/6 Installing /etc/systemd/system/asus-eco.service"
install -m 0644 "$HERE/asus-eco.service" /etc/systemd/system/asus-eco.service

echo ">> 5/6 Installing udev rule /etc/udev/rules.d/99-asus-eco.rules"
install -m 0644 "$HERE/99-asus-eco.rules" /etc/udev/rules.d/99-asus-eco.rules

echo ">> 6/6 Activating"
if command -v restorecon >/dev/null 2>&1; then
  restorecon -F /etc/asusd/asusd.ron /usr/local/bin/asus-eco-apply.sh \
                /etc/systemd/system/asus-eco.service /etc/udev/rules.d/99-asus-eco.rules 2>/dev/null || true
fi
systemctl daemon-reload
systemctl restart asusd.service
systemctl enable --now asus-eco.service
udevadm control --reload-rules 2>/dev/null || true

echo
echo "================= VERIFICATION ================="
printf 'platform_profile : '; cat /sys/firmware/acpi/platform_profile 2>/dev/null
printf 'fan curves       : '; asusctl fan-curve --get-enabled 2>/dev/null | paste -sd' ' -
printf 'profile tuning   : '; asusctl profile tuning 2>/dev/null
printf 'EPP (policy0)    : '; cat /sys/devices/system/cpu/cpufreq/policy0/energy_performance_preference 2>/dev/null
printf 'boost            : '; cat /sys/devices/system/cpu/cpufreq/boost 2>/dev/null
printf 'PPT pl1/pl2/pl3  : '
for a in ppt_pl1_spl ppt_pl2_sppt ppt_pl3_fppt; do
  printf '%s ' "$(cat "/sys/class/firmware-attributes/asus-armoury/attributes/$a/current_value" 2>/dev/null)"
done
echo
printf 'PPD              : '; systemctl is-active power-profiles-daemon.service 2>/dev/null || true
echo "================================================"
echo
echo "Expected: platform_profile=performance, fan curves enabled, profile tuning=true,"
echo "          boost=0, EPP=power, PPT=45/65/65."
echo "Power limits require profile tuning with a custom fan curve enabled."
echo
echo "Tuning is saved per power source. The udev rule reapplies it on battery."
echo
echo "To reapply after suspend or a power source change:"
echo "   sudo systemctl start asus-eco.service"
