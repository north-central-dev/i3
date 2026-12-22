# Rootless Docker for context users

Use this optional integration when each Linux account needs its own Docker daemon, socket, images, containers and volumes. The main desktop tool works without Docker.

## Prerequisites

- Install Docker CE and `docker-ce-rootless-extras` from the official Docker repository for [Fedora](https://docs.docker.com/engine/install/fedora/) or [Ubuntu](https://docs.docker.com/engine/install/ubuntu/). Check that `docker` and `dockerd-rootless-setuptool.sh` are available.
- Install `acl` using DNF or APT. Each account needs at least 65,536 subordinate IDs in both `/etc/subuid` and `/etc/subgid`. The installer checks these ranges and does not allocate them. Never assign overlapping ranges.
- The account must have a working systemd user manager and permission to use rootless user namespaces. See [Docker rootless prerequisites](https://docs.docker.com/engine/security/rootless/) for distribution-specific restrictions. Keep AppArmor and SELinux protections in place.

## Install and verify

Run from the host at the repository root. Choose all registered contexts or provide specific usernames:

```bash
bash docker-rootless/install.sh
# Or target one user:
bash docker-rootless/install.sh ctx-work
```

The installer starts the user manager, applies the account's **Linger** preference, enables its Docker service and verifies the rootless security option. It adds `DOCKER_HOST` and `DOCKER_CONTEXT` to the user's shell startup file. The socket is `unix:///run/user/<uid>/docker.sock`. It does not add users to the privileged `docker` group or migrate existing containers.

Open a fresh terminal in the context and run without sudo:

```bash
systemctl --user status docker.service
docker context show
docker info
docker run --rm hello-world
```

To keep services after logout or start them at boot, stop the graphical session and run `sudo in3 add work --update --linger` on the host. `--no-linger` disables this for the whole account. Rerun the installer for new accounts. Published ports still share the host network. Bind development services to loopback unless you intend to expose them.

## Existing storage and ACLs

Run `in3-docker-storage` in the context to inspect default ACLs without modifying data. The helper uses a rootless user namespace. If inherited ACLs are causing problems, back up your data and stop containers cleanly before proceeding:

```bash
systemctl --user stop docker.service docker.socket
in3-docker-storage --repair-default-acls
in3-docker-storage
systemctl --user start docker.service
```

The repair backs up ACLs under `~/.local/state/in3ception/docker-acl/` with namespace IDs and removes default ACLs only. It preserves access ACLs and volumes. Previously inherited permissions may require recreating affected containers with their volumes preserved. Never apply recursive permission changes to live Docker storage.
