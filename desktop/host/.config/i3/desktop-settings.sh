#!/usr/bin/env bash
set -euo pipefail

# Reapply on i3 startup/reload so the active X11 session matches the dotfiles.
xrdb -merge "$HOME/.Xresources"
setxkbmap -layout us -variant intl

# GTK applications that read the desktop settings through GSettings.
if command -v gsettings >/dev/null 2>&1 &&
  gsettings writable org.gnome.desktop.interface font-name >/dev/null 2>&1; then
  gsettings set org.gnome.desktop.interface font-name 'Adwaita Sans 11'
  gsettings reset org.gnome.desktop.interface document-font-name
  gsettings reset org.gnome.desktop.interface monospace-font-name
  gsettings set org.gnome.desktop.interface color-scheme 'prefer-dark'
  gsettings set org.gnome.desktop.interface gtk-theme 'Adwaita-dark'
fi
