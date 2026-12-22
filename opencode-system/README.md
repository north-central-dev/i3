# OpenCode per Linux account

This optional integration installs OpenCode for each selected account and assigns each backend a separate local port. Session data and credentials stay in that user's home. It does not publish a web service to the Internet.

## Install

Run one of these commands from the host, at the repository root:

```bash
bash opencode-system/install.sh            # Registered contexts
bash opencode-system/install.sh ctx-work   # One account
```

The installer uses the existing executable when available. Otherwise it downloads `https://opencode.ai/v2/install` and runs it as the target user. Review the upstream installer before trusting it. Open a fresh terminal as that user and run `opencode`. Authenticate separately for each account.

The installer tracks port assignments in a root-managed registry and uses ports 49400–65535. A backend may stop when its port changes. Repeating the command keeps valid assignments. Rerun it after creating accounts. To include the host, supply its username explicitly. Check that port assignments do not conflict before using [remote access](../remote-access/README.md).

To choose a port manually, run `opencode service set port 49375` as the relevant account before starting its backend. Pick an unused port per account. The managed installer may replace manual assignments. Do not share credentials, session directories or a single authenticated backend between unrelated accounts.

## Retire an older shared backend

This migration tool applies only to an earlier system-wide shared installation. Review the plan and back up your data before applying it:

```bash
sudo python3 opencode-system/uninstall.py --dry-run
sudo python3 opencode-system/uninstall.py
```

The tool stops the managed shared service, restores backed-up executables, removes its access grants and archives service files. It preserves user data and credentials. If the original unit has already been removed, specify the previous owner with `--backend-user USER`. Existing sessions remain with their original accounts. Open a new shell and verify each account independently.
