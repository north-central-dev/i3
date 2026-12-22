# in3 user guide

[Overview](README.md) · [Architecture](ARCHITECTURE.md) · [Privacy](#privacy-checklist) · [Recovery](#recovery-and-diagnostics)

## Ubuntu setup

On Ubuntu 24.04 LTS, enable the Universe repository if needed. From your normal account:

```bash
sudo apt update
sudo apt install git python3 i3-wm i3status xterm
```

Log out, choose **i3** in your display manager and log in. Let i3 generate its configuration. Open a terminal and check that `echo "$XDG_SESSION_TYPE"` prints `x11` and `i3-msg -t get_version` succeeds. Follow the [installation steps](README.md#get-started). Ubuntu uses Xephyr. The native Weston modules target newer APIs than Ubuntu 24.04 provides.

## Fedora setup

Use Fedora 44 i3 or an existing i3 session on X11. Install Git and Python 3 if missing, then follow the [installation steps](README.md#get-started). The installer uses DNF to resolve X11 utilities, Weston, development headers and build tools. An existing accelerated OpenGL driver is required for the Weston backend. Choose Xephyr if you only need a conventional desktop.

## What the installer changes

Run `bash install.sh` in the checkout to choose components interactively. Press Enter for the defaults (in3g and in3t). Omitted components stay installed. Repeat the command after updating the checkout. `--skip-packages` assumes core dependencies are already installed. Optional integrations have their own prerequisites.

```bash
bash install.sh --components in3g,in3t
bash install.sh --components in3t --skip-packages
bash install.sh --components in3g --no-configure-i3
```

- Commands go in `/usr/local/bin`, helpers in `/usr/local/libexec` and resources in `/usr/local/share`. The installer validates a limited sudoers rule with `visudo` and installs a Polkit action for graphical administration.
- in3 keeps its own configuration under `/etc/in3ception/<host-uid>/`. Accepting the defaults does not create or edit host dotfiles, read your i3 config into the template, change the host modifier, run desktop utilities or write system-wide Kitty settings.
- Reinstalling without choices preserves existing settings, templates and context layouts. It does not undo changes made by older versions. If you previously installed an imported template, use `--template minimal` to stop using it for future desktops. Check older `config.in3-backup-*` files before manually restoring a host config.
- The installer uses the invoking user as the host. If already root, supply `--host-user USER`. Avoid running the installer from an untrusted checkout.

## Optional desktop settings

Run `bash install.sh` to choose components, navigation, a context template and individual extras. Each desktop change is opt-in. Use `--components` to skip the questions. For example:

```bash
# Add only in3 shortcuts and the session watcher, retaining your modifier
bash install.sh --components in3g --configure-i3

# Start Redshift at login without adding in3 shortcuts
bash install.sh --components in3g --customize redshift

# Combine shortcuts with selected extras
bash install.sh --components in3g --configure-i3 --customize polkit,redshift,volume
```

**Navigation** appends one `include /etc/in3ception/<host-uid>/host.conf` line to `~/.config/i3/config` or `~/.i3/config`. It enables the switcher, context shortcuts, placement rules, background preloading and the watcher for focus, clipboard and display changes. You can also add the include manually. Without it, run `in3g`, `in3 start ID` and `in3 switch` from the host. Host bindings take priority when both desktops use the same combination.

**Extras** use a marked block in your existing i3 config, except for `alt`, `kitty` and `status`. The installer checks the candidate with `i3 -C`, saves a private timestamped backup before editing and leaves activation up to you. Log out and back in to start login programs. Use `i3-msg reload` for bindings only. If you see a conflict, remove the conflicting option or use manual integration.

| Option | Effect |
| --- | --- |
| `redshift` | Start Redshift at login with 5000 K day / 4000 K night. Configure location locally if needed. |
| `kitty` | Create `~/.config/kitty/kitty.conf` only if missing. Existing Kitty settings stay untouched. |
| `status` | Create a battery and clock configuration for i3status if neither `~/.config/i3status/config` nor `~/.i3status.conf` exists. |
| `alt` | Explicitly change the host `set $mod` to `Mod1`. |
| `polkit` | Start an authentication agent for graphical account changes. Skip if one is already running. |
| `lock`, `numlock`, `keyboard` | Enable xss-lock with i3lock, turn on Num Lock, or set US international keyboard layout. |
| `dpi`, `dark`, `font` | Merge 120 DPI X resources, request the GTK dark theme, or set the GTK interface font. GTK preferences persist. |
| `flameshot` | Add screenshot bindings and enable legacy X11 capture for the host on Flameshot 14+. |
| `brightness`, `volume`, `media` | Add brightness, volume or media player keys. |
| `power`, `asus` | Add power profile or ASUS fan profile shortcuts. Requires working `powerprofilesctl` or `asusctl`. |
| `network`, `bluetooth`, `autostart` | Start the NetworkManager applet, Blueman tray or XDG autostart applications. |

Omitting `--customize` preserves your previous choices. Selecting startup programs or shortcuts replaces the previous marked block, so list all you want to keep. `--customize none` removes only that block. It leaves the navigation include, modifier, existing files, installed packages and already applied preferences alone. Remove the include manually to disable navigation. `--no-configure-i3` rejects extras that would edit i3.

### Context templates

`--template minimal` uses independent Alt bindings, xterm and rofi, with no host files. `--template bundled` uses the project's tabbed layout, Kitty, i3status and screenshot shortcuts inside contexts. `--template host` explicitly imports your current i3 configuration. You can select extra files separately:

```bash
bash install.sh --components in3g --template host --import-assets status,rofi
```

Available groups: `status` (i3status), `rofi` (themes), `xresources`, `kitty` and `scripts` (i3 shell scripts). Review the files for private information and commands before copying them. The root-only template is used for new or explicitly rebuilt desktops. Existing desktops keep their layouts until rebuilt.

## Create and manage accounts

Run `in3g` to open the management menu. With navigation enabled, **Ctrl+Super+Space** also opens it. Super is usually the Windows key. Choose **Create user / context** and an ID using lowercase letters, digits, `_` or `-`. Keep the ID short enough for the `ctx-` username prefix. Each context needs a unique user and display. The menu suggests available display, workspace and shortcut numbers.

Select a setting to see its help. **Save** requests administrator authentication. **Cancel** or Escape discards edits. A new account gets a private home (0700), `.ssh`, `.aws` and `src`. To associate an existing regular user, select **Use existing account** or pass `--use-existing-user`. This changes home permissions and allows the host to enter that account. Choose an account you control.

**Set Unix password** is optional and separate from the administrator prompt. It sets the account login password. The host can open the context without it. **Preload at login** starts the desktop in the background. **Linger** lets services for the entire account start at boot and survive logout. Both options default to off.

Equivalent commands from a host terminal:

```bash
sudo in3 add work --user ctx-work --name WORK --key 2 --no-clipboard
sudo in3 add personal --user ctx-personal --name PERSONAL --key 3
in3 start work
in3 start personal --background
in3 switch
in3 host
```

Use `sudo in3 add` without an ID for interactive setup. Stop a graphical session before editing its settings. An update preserves the Linux user and home. Save open files before stopping.

```bash
in3 stop work
sudo in3 add work --update --geometry auto --key 4 --autostart
sudo in3 add work --update --color '#346077' --browser firefox --reset-i3
in3 start work
```

**Import host i3 config only** replaces the template with the host configuration and no extra files after confirmation. **Configure → Rebuild i3 and utilities** or `--reset-i3` applies the template, color and browser to a context, replacing its local customizations. The previous inner i3 config is backed up. Choose `none` for no browser. A selected browser must already be installed.

Use **Wallpaper** for a live change. The host reads a regular PNG, JPEG, WebP, GIF or BMP up to 32 MiB and copies it for the context. Clear the path for a black background. For a stopped context:

```bash
sudo in3 add work --update --wallpaper "$HOME/Pictures/work.png"
```

## Graphical shortcuts

Super shortcuts require navigation integration. Alt shortcuts below apply inside nested desktops; the host keeps its existing bindings.

| Keys | Action |
| --- | --- |
| Ctrl+Super+Space | Manage accounts, view logs or open diagnostics |
| Super+Tab / Super+Shift+Tab | Cycle through sessions forward / backward |
| Enter / Escape in the switcher | Open the selection, starting it if needed / cancel |
| Ctrl+Super+1 or Super+Escape | Return to the previous host workspace |
| Ctrl+Super+2–9 or 0 | Start or enter the assigned context |
| Alt+digit | Switch workspaces on the active desktop |
| Alt+Shift+digit | Move the focused application on a standard i3 setup |
| Alt+f | Toggle application fullscreen |
| Alt+Return / Alt+d | Terminal / launcher with bundled defaults |

Release Super to enter an open session. A stopped session waits for Enter. Switching leaves programs running. `in3 toggle work` focuses or starts the desktop. `in3 stop work` ends its graphical process group, including programs without visible windows. Independent services and terminal sessions have their own lifetimes.

## Terminal and SSH

From the host account on a Linux console, or after signing in to the host over SSH, run `in3t`. To jump directly to a context, use `in3t enter work`. For a single SSH command allocate a TTY: `ssh -t user@your-host in3t`.

The sidebar opens in navigation mode. It shows the user and terminal count for each context. Use `j/k` or the arrow keys to select, Enter or `l` to open, and `h`, `q` or Escape to return to your terminal. **F2** focuses the sidebar and **F1** opens help. Each account has a Neovim tab with its own splits.

While typing, Space and Ctrl go to your application. Press **Escape twice** or **Ctrl+\\ then Ctrl+n** to navigate. Press `i` to type again. Use `h/j/k/l` to move focus, or press Space followed by:

| Key | Action |
| --- | --- |
| `c` | Open the sidebar |
| `v` / `s` | Split side by side / top and bottom |
| `h j k l` / `H J K L` | Focus / resize a pane |
| `n` / `p` | Next / previous tab |
| `z` | Toggle zoom |
| `?` | Help |
| `q` | Detach and keep processes running |

**F10** detaches just this client, even when typing. Reconnect with `in3t`. `exit` ends one shell. Closing Neovim with `:qa!` can terminate all its shells. Sessions survive disconnections while tmux and the machine remain running. Multiple clients share the editor and its smallest screen size. The current tmux session is `in3t-ui`; previous sessions named `in3t` remain accessible with `tmux attach -t in3t`.

## Graphics

Xephyr runs a nested X server and supports ordinary i3 applications. `auto` geometry follows the host monitor. To select it explicitly on either distribution:

```bash
in3 stop work
sudo in3 add work --update --backend xephyr --gpu auto
in3 start work
```

On Fedora, Weston hosts a rootful Xwayland window for the entire desktop. The compositor uses the monitor refresh rate in `auto` mode and reduces work when hidden. Setting a specific refresh rate does not force an application's frame rate. A hidden desktop can keep computing. GPU devices are shared.

```bash
sudo in3 add gaming --backend weston --gpu auto --refresh auto
in3 start gaming
in3 fps gaming --seconds 15
```

Keep animation visible while measuring. `fps` measures compositor presentations to Xorg. For NVIDIA PRIME offload, install a compatible driver yourself, stop the session and run `sudo in3 add gaming --update --backend weston --gpu nvidia`. For a fixed refresh rate use `--refresh 120` (10–600 Hz, subject to host limits). After Weston upgrades rerun the installer to rebuild native modules against matching headers. `desktop/steam-gpu-test.py` is an experimental standalone test for an existing `ctx-steam` user, separate from normal installation.

## Privacy checklist

- Check `whoami`, `echo "$HOME"`, `git config user.name` and `git config user.email` before committing. Git records author information in history. Use a verified noreply address if needed. Keep SSH, cloud and browser credentials in the appropriate home.
- **Share clipboard** copies text and PNG data across the host and participating desktops. It excludes PRIMARY and file transfers. New contexts start with sharing off. Older contexts without a saved preference retain the old sharing behavior. To disable it, stop the desktop and run `sudo in3 add work --update --no-clipboard`.
- The host controls desktop sessions. A context can use host audio and potentially recording devices. Video devices, GPU, network and loopback are shared. Do not grant access to untrusted users or expose local services without authentication.
- Treat account names, context labels, Git settings and wallpaper paths as local metadata. Context JSON, generated i3 files and some logs can be readable by other local accounts. Keep credentials out of names, startup commands and templates. On older installations reselect or clear personal wallpapers to replace old copies.
- Optional [remote access](remote-access/README.md) has additional risks. A local process that can reach the authenticated gateway can operate its configured backends. Keep it disabled on shared machines.

## Recovery and diagnostics

Run these commands as the host user:

```bash
in3 doctor
in3 status
in3 logs work
in3 reset
```

Use **Diagnostics** for missing dependencies and sudo authorization. **Last error** reopens the latest menu error. `in3 reset` restores normal host navigation without closing contexts and also works from a TTY. If necessary specify `in3 reset --host-user USER`. It refuses to change sessions if it cannot identify a unique host i3 process.

For a partial session, save work where possible, check `in3 logs work`, stop it and start it again. Inspect `$XDG_RUNTIME_DIR/in3ception/work/` for graphics logs. If terminal access fails, confirm you are the registered host and the context exists. Review logs and redact usernames, hostnames, paths, account identifiers and credentials before sharing.

## Tests

```bash
python3 -B -m unittest discover -s tests -v
```

Run as a regular user in a disposable session. Live graphics tests can move the pointer and open windows. Tests requiring a display, audio server, development headers or specific tools may skip. Set `IN3_GPU_PERF_TEST=1` only for the optional live high-refresh test. Installation and service lifecycle checks require a real systemd login for full coverage.
