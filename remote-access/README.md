# Optional remote access

Use a dedicated SSH endpoint for `in3t` and a web gateway for your OpenCode backends. Both listen on loopback. A separately configured Cloudflare Tunnel can publish them behind Cloudflare Access. Web access works independently of SSH.

**Only enable the gateway on a trusted, single-owner machine.** The gateway can authenticate to all configured OpenCode backends. Any local process that can reach it on `127.0.0.1:8787` can use those backends without going through Cloudflare. Browser tabs and URL prefixes do not isolate mutually untrusted users. A single authorized identity can access all contexts. Never expose the portal directly or bypass Access.

## 1. Prepare local services

Install [OpenCode per user](../opencode-system/README.md) and assign distinct ports. Keep any existing SSH and firewall settings under review. On Ubuntu you must install `openssh-server` yourself first. Installing it may enable network SSH automatically; check `ssh.socket` and `ssh.service` and your firewall. Avoid disabling a connection you depend on. On Fedora the preparer can install OpenSSH and SELinux tools and assign an unused SSH port to the appropriate SELinux type.

From the repository root, replace `example.com` with your own domain and `alex` with your host username throughout this guide:

```bash
bash remote-access/setup.sh prepare --domain example.com
sudo in3-remote status --host-user alex
curl http://127.0.0.1:8787/health
```

Use `--skip-packages` when dependencies are present. If you selected `remote` in the main installer, run `prepare` with your actual domain before connecting the tunnel. The command starts per-user backends and installs:

- `in3-remote-ssh.service`: host account only, key authentication, no root logins, `127.0.0.1:2222` by default.
- `in3-remote-portal.service`: local inventory at `127.0.0.1:8787`. The `/health` response reports `proxy_ready` for the gateway process. It does not verify external access or every backend.

`prepare` does not create DNS records or start a new tunnel. A previously enabled gateway stays enabled. Use `--ssh-port` and `--portal-port` for custom ports during initial setup. Keep tunnel routes in sync with them.

## 2. Protect SSH and connect the tunnel

Install `cloudflared` in a trusted root-owned location. In Cloudflare, configure a remotely managed tunnel and a self-hosted Access application protecting `ssh.example.com`. Use a single Allow policy limited to your email. Configure SSH DNS and route `ssh.example.com` to `ssh://127.0.0.1:2222`. Verify access restrictions before starting any connector.

```bash
cp -n remote-access/cloudflare.example.json remote-access/cloudflare.json
```

Fill in the account ID, zone ID, tunnel UUID, SSH Access application UUID and authorized email in the local copy. Git ignores this file. **Never add tokens to it.** Run:

```bash
bash remote-access/setup.sh connect-api
```

Enter the Cloudflare API token at the hidden prompt. The command checks the application, policy, tunnel identity and SSH route before obtaining the tunnel credential. It installs `in3-remote-tunnel.service`. The API token stays in memory. The tunnel token is stored in `/etc/in3/remote/tunnel-token` with mode 0600 and supplied via systemd credentials. Installed Cloudflare settings are also restricted to root. Use `sudo in3-remote connect-api` to reuse those settings.

For SSH alone, `sudo in3-remote connect --access-ready` accepts a tunnel token directly. This method relies on your manual verification of the Access policy and routes. It does not prepare the API settings needed for web publication.

## 3. Publish the web gateway only if needed

Read the local access warning above first. After `connect-api`, run:

```bash
bash remote-access/setup.sh gateway
in3-remote instructions
```

This step changes remote infrastructure. It validates available backends, enables the local proxy, prompts for an API token and configures Access, a tunnel route and a proxied DNS record for `code.example.com`. It requires appropriate Access, Tunnel and DNS edit permissions on your account and zone. It rejects conflicting resources. A failed publication can leave the local gateway active. Check the service before retrying.

Open `https://code.example.com` from the remote device, sign in through Access and select a context. The gateway uses separate backend prefixes and automatically supplies configured credentials. OpenCode passwords are stored in `/etc/in3/remote/context-passwords.json` (root, 0600) and passed via `LoadCredential`. Treat any pairing QR code or link as secret. Do not post screenshots or share browser URLs containing authentication parameters.

## 4. Connect a terminal

For Android with Termux, after publishing the gateway, open `https://code.example.com/setup/ssh` and download the script. Alternatively, run `sudo in3-remote ssh-setup` on the host for a QR code. Review the downloaded script before running these commands in Termux:

```bash
termux-setup-storage
bash ~/storage/downloads/in3-ssh-setup.sh
```

Grant file access when prompted. The script creates a dedicated key and configures SSH while preserving existing keys. On the host, run `in3-remote ssh-authorize` **without sudo** and paste only the public key. Verify the fingerprint against your phone.

On other clients, install OpenSSH and `cloudflared`, generate a key with `ssh-keygen -t ed25519` if needed and authorize its public key on the host. Add this to the client’s `~/.ssh/config`:

```sshconfig
Host in3
    HostName ssh.example.com
    User alex
    ProxyCommand cloudflared access ssh --hostname %h
```

From the client, run `ssh in3`. After signing in, run `in3t`. Use F10 to detach.

## Maintenance

- `sudo in3-remote start --host-user alex` refreshes backend state and credentials.
- `bash remote-access/setup.sh update` updates the installed command and gateway. Web connections can reconnect; this action leaves Cloudflare settings alone.
- To stop exposure, stop the managed tunnel with `sudo systemctl disable --now in3-remote-tunnel.service`. Review other connectors, DNS, routes and Access policies in Cloudflare. Remove obsolete credentials there. Stop the portal and dedicated SSH units separately if you no longer need local access.
- The gateway adapts the OpenCode web bundle. A new upstream version may require adapter changes. If validation fails, check local versions before publishing.
