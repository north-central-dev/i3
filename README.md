# in3 · One Linux user per desktop

Switch between personal and work desktops without logging out or closing your apps. Each desktop has its own Linux account, home directory, browser profiles, Git identity and SSH keys. Open the same project from a terminal over SSH when you are away from your desk.

Think of the workflow as **Docker for desktops**: give an environment a name, start it when you need it, and stop it when you are done. Under the hood, in3 uses Linux users, file permissions and nested i3 sessions. Your files survive a stop, and Docker is optional.

## Why use it?

Imagine you work on two projects that use different accounts on the same Git server. Create `work` and `personal`, set up each account once, then switch with `in3 switch`. Your browser stays signed in, your shell uses the right home directory and your editor stays open where you left it.

| Interface | What you get |
| --- | --- |
| `in3g` · graphical desktop | A separate i3 session in a host workspace, with its own authenticated X display. |
| `in3t` · terminal desktop | A Neovim sidebar, tabs and terminal splits. tmux keeps them running when you disconnect. |

Both use the same registered accounts. A context's graphical session can be closed while its terminals are running.

## Get started

Use an **i3 session on X11** with systemd, Python 3, Git and sudo. The host is your main Linux account. Run these commands as that user.

| System | Graphical backend | Packages |
| --- | --- | --- |
| Fedora 44 i3 | Weston + Xwayland by default, or Xephyr | DNF |
| Ubuntu 24.04 LTS | Xephyr | APT, including Universe |

On Ubuntu Desktop, [install i3 and select it at login](GUIDE.md#ubuntu-setup) first. A standard GNOME Wayland session cannot host in3g.

```bash
git clone https://github.com/north-central-dev/i3.git
cd i3
bash install.sh
```

**Press Enter to keep your desktop as it is.** The defaults install in3g and in3t, leave your i3 config, modifier and Kitty settings alone, and use a minimal layout for new desktops. Installation uses sudo for packages, commands and account permissions.

You can opt into [shortcuts, Redshift and other settings](GUIDE.md#optional-desktop-settings) individually. For a non-interactive installation with no desktop changes, use `bash install.sh --components in3g,in3t`.

### Try your first desktop

1. Run `in3g` from a host terminal and select **Create user / context**. If you have no graphical Polkit agent, run `sudo in3 add work` instead and skip step 2.
2. Enter `work`. Review the suggested `ctx-work` account and select **Save**. Authenticate when prompted.
3. Run `in3 start work` from the host. Inside the new desktop, press **Alt+Return** and run `whoami`. You should see `ctx-work`.
4. Use your usual host workspace shortcuts to return. With optional i3 integration, **Super+Escape** returns to the host and **Super+Tab** switches sessions.

From a host terminal:

```bash
in3 status             # List desktops and their state
in3 start work         # Start or focus a desktop
in3t enter work        # Open a terminal as ctx-work; F10 detaches
in3 stop work          # End the graphical session; save your work first
```

For terminal use alone, install with `bash install.sh --components in3t`. This works without X11 and uses existing registrations. Use in3g for initial account setup.

## Privacy and limits

Use in3 for accounts you control on a trusted computer. All contexts share the kernel, network, installed programs and hardware. The host manages the sessions and can enter the registered accounts. **This is not a sandbox for untrusted software.**

Clipboard sharing starts **off for new contexts**. Existing settings are preserved. Review [shared resources and local metadata](GUIDE.md#privacy-checklist) before using sensitive accounts. The installation above does not publish any services.

## More information

- [User guide](GUIDE.md) · shortcuts, configuration, graphics, SSH, recovery and tests
- [How it works](ARCHITECTURE.md) · session lifecycle and trust boundaries
- Optional: [Rootless Docker](docker-rootless/README.md) · [OpenCode](opencode-system/README.md) · [Remote access](remote-access/README.md)

Bug reports and patches are welcome. Include your distribution, desktop backend, steps to reproduce and expected behavior. Remove private data from logs before posting. Report security issues privately through [GitHub security advisories](https://github.com/north-central-dev/i3/security/advisories/new).

in3 is free software licensed under the [GNU General Public License version 3](LICENSE).
