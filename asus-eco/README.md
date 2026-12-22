# Optional ASUS power and fan settings

This separate hardware utility is independent of in3. It targets compatible ASUS laptops with `asusd`, `asusctl` and `asus-armoury` on Fedora. It is not part of the Ubuntu desktop installation.

**Check your firmware limits and cooling requirements first.** The example curves and power limits are hardware-specific. Review `asus-eco-apply.sh` before applying them. The script selects the Performance fan profile, enables custom curves and profile tuning, sets the CPU energy preference to `power`, disables boost and requests 45/65/65 W limits. A fan curve does not guarantee a maximum temperature.

```bash
sudo bash asus-eco/install.sh
sudo systemctl status asus-eco.service
sudo journalctl -u asus-eco.service
```

The installer backs up `/etc/asusd/asusd.ron`, changes asusd settings, disables `power-profiles-daemon` to avoid conflicts, and installs a systemd service and udev rule. Settings can differ between battery and AC power. Check the reported values and warnings after switching power source or resuming. To reapply, run `sudo systemctl start asus-eco.service`.

To remove the automation, disable the service, remove `/etc/udev/rules.d/99-asus-eco.rules`, `/etc/systemd/system/asus-eco.service` and `/usr/local/bin/asus-eco-apply.sh`, reload systemd and udev, and restore your saved asusd configuration. Restore the previous power manager and firmware settings as appropriate. Removing the files alone does not revert hardware settings.
