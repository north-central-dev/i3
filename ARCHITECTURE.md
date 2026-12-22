# How in3 works

A **host** is the Linux account that owns the main i3 session. A **context** maps a short ID to a different Linux account, a home directory and a set of desktop settings. The host can switch among several contexts without ending their processes.

```text
Host account
├── i3 on X11
│   ├── host workspaces
│   ├── workspace 89 → nested display → i3 as ctx-personal
│   └── workspace 90 → nested display → i3 as ctx-work
└── in3t → tmux → Neovim
    ├── HOST tab → host shell
    ├── personal tab → shell as ctx-personal
    └── work tab → shell as ctx-work
```

## Registration

`installer.py` selects components. The graphical installer copies `in3ception.py` to `/usr/local/bin/in3` and installs `in3g` as a menu shortcut. The commands and helpers use Python's isolated mode. The installer and administrative commands need root privileges. The menu itself runs as the host. It sends requests to a Polkit-authorized helper that validates the request before changing the system.

Each host has a directory under `/etc/in3ception/<host-uid>/`:

| Path | Purpose |
| --- | --- |
| `contexts/<id>.json` | Account, display, workspace, graphics and startup preferences |
| `template.json` | Minimal context settings by default, or a selected bundled or imported template |
| `host.conf` | i3 include containing shortcuts and window placement rules |
| `i3/<id>.conf` | Generated i3 settings read by the context |
| `wallpapers/<id>.image` | Optional copy of a host-selected image |

The host and context must be distinct accounts. A user can belong to only one context across registered hosts. Private home permissions prevent routine access by other users. The registry is administrative metadata, so do not store secrets in it.

## Graphical lifecycle

1. `in3 start ID` checks the registry and session state. For a running desktop, it moves the window back to its assigned workspace and focuses it unless `--background` was requested.
2. For a new session the host starts a nested display, generates a random X cookie and supplies it to `xauth` and the session helper over standard input. Xephyr provides an X server directly. On Fedora, Weston runs a rootful Xwayland surface in a nested window.
3. A sudoers rule lists specific helper commands and context IDs. The session helper sets up the target user's runtime, X authority and user bus, and starts an SSH agent and i3 in a dedicated systemd service. Applications inherit the context environment. The optional audio bridge forwards to the host sound server.
4. With optional i3 integration, `in3 watch` observes focus and display changes. It switches i3 modes so the active desktop receives its shortcuts. For opted-in contexts it also synchronizes the clipboard. The Weston modules manage presentation timing, pointer capture and the root surface.
5. `in3 stop ID` stops the graphical service and its descendants, tears down graphical resources and preserves user files. Separate systemd user services, tmux terminals and processes outside that service can remain alive.

The host window and systemd service are checked independently. A partial state means only one is still present. See [recovery](GUIDE.md#recovery-and-diagnostics).

## Terminal lifecycle

`in3t.py` reads registered accounts and starts or attaches to `in3t-ui`. `desktop/terminal.lua` manages the Neovim sidebar, tabs and terminal buffers. Each non-host shell enters through `/usr/local/libexec/in3/terminal`, which checks the calling UID and requested context. It builds a clean environment and switches to the target home and user. This path does not depend on a running graphical desktop.

## Trust boundaries

The host is trusted to control each registered account. Reused desktop assets can contain executable commands and personal information. Review them before importing. X11, GPU, audio, networking, loopback and the kernel are shared resources. Use separate machines or suitably isolated virtual machines for mutually untrusted workloads. See the [privacy checklist](GUIDE.md#privacy-checklist) and [remote gateway risks](remote-access/README.md).
