---
type: Environment
title: Agent dev environments
description: "How the devenv manager provides per-project dev containers for Paperclip agents on the Paperclip host: architecture, isolation, ports, MCP tools, the setup flow through Paperclip approvals, and operations."
tags: [environments, agents, paperclip, devenv, ssh, operations]
status: draft
generated:
  by: claude-code/opus-5.5
  at: 2026-11-05T00:00:00Z
---

# Agent dev environments

Paperclip agents develop and test inside **per-project dev containers** on the Paperclip host, through
Paperclip's SSH execution environment. The containers are built from each repository's
`.devcontainer/` by the **devenv manager** (`devenv/` in this repository) and run under an
isolated account (called `agentdev` here). The manager holds no GitHub credential: Paperclip syncs the worktree into
the container on every run and writes new commits back, and pushes go through Paperclip's
managed GitHub launchers. Epic 0010 tracks the work ([roadmap](../work/index.md)). Every
host, address and port is a setting ([Configuration](configuration.md#devenv-manager-devenv));
the values below are placeholders.

```mermaid
flowchart LR
  pc[Paperclip server] -->|SSH host-ip:project port| dc[devenv-PROJECT container, agentdev]
  pc -->|MCP + bearer token, host-ip:manager port| mgr[devenv manager, agentdev]
  mgr -->|rootless Docker socket| docker[agentdev Docker daemon]
  docker --> dc
  mgr -->|copies synced worktree to build .devcontainer| dc
```

**Nodes**

| Node | What it is |
| --- | --- |
| Paperclip server | Runs the agent harness locally, or remotely through an SSH environment |
| devenv-PROJECT container | Project dev image plus agent overlay: sshd (user `agent`, key-only, no sudo), node, claude CLI, git |
| devenv manager | MCP server (`kb-devenv` image), a compose stack in the `agentdev` account |
| agentdev Docker daemon | Rootless Docker of the `agentdev` account |

**Edges**

| From | To | Relationship | Evidence |
| --- | --- | --- | --- |
| Paperclip server | devenv-PROJECT container | SSH execution (workspace synced per run) | visible: SSH trial 2026-11-05 |
| Paperclip server | devenv manager | MCP tool calls through a Paperclip connection | visible: client test 2026-11-05 |
| devenv manager | agentdev Docker daemon | builds and runs containers | visible: `compose.yaml` socket mount |
| devenv manager | devenv-PROJECT container | copies the synced worktree out as the build context | visible: `server.py` `_export_workspace` |

## Isolation

- `agentdev`: a dedicated account with a locked password, no sudo, no groups, lingering, and its
  own rootless Docker. Agents' builds and installs cannot reach Paperclip, its database or its
  secrets.
- Egress: restrict the account's traffic (for example with nftables) to the internet, DNS, the
  model gateway and Paperclip's public HTTPS URL; reject the LAN, other accounts' ports and
  internal services.
- Why Paperclip's URL is open: `claude_local` remote runs reach the Paperclip API through the
  SSH callback bridge, but its managed `git`/`gh` launchers fetch GitHub credentials from the
  instance's public URL (`heartbeat.ts`), so SSH runs need that one path to fetch and push.
- Paperclip reaches dev containers and the manager on `DEVENV_HOST_IP` (`<host-ip>`), which
  should be a private address not exposed to the LAN: the manager on `DEVENV_MANAGER_PORT`
  (`<manager-port>`), dev containers in `DEVENV_PORTS` (`<ssh-port-range>`).
- The manager requires a bearer token known only to the Paperclip connection, so agents cannot
  call it directly and bypass Paperclip's approvals.

## Setting up a project (agent, with approvals)

Once per company, the owner adds the manager as an MCP connection (`http://<host-ip>:<manager-port>/mcp`,
header `Authorization: Bearer <DEVENV_TOKEN>`) and sets **ask first** on `devenv_create`,
`devenv_rebuild`, `devenv_install` and `devenv_expose`. Then, per project:

1. The agent generates an ed25519 key pair and submits the private key as a **secret proposal**
   (for example `DEVENV_SSH_KEY_<PROJECT>`); the owner approves the card. The key is never printed.
2. The agent calls `devenv_create(project, public_key, private_key_secret)` (approval card), then
   polls `devenv_status` until `running`. The container starts from the default image.
3. **Environments → new SSH environment** with the settings `devenv_status` returns (host
   `<host-ip>`, the project's port, user `agent`, workspace `/home/agent/workspace`, the
   private-key secret, the `knownHosts` line with strict checking), selected on the project, then
   probed. Instance admins do this, or an agent granted `environments:manage`.
4. After the first run has synced the repository, the agent calls `devenv_rebuild` (approval
   card). The manager builds `.devcontainer/` from the synced worktree and swaps the container
   once no agent session is running in it. Rebuild again whenever `.devcontainer/` changes.

System packages: preferably a pull request to `.devcontainer/` followed by `devenv_rebuild`, so
the review is the approval; `devenv_install` (approval card) for urgent needs, persisted for
rebuilds.

## Per-project settings (host admin only)

By default every dev container gets the same limits (`DEVENV_MEMORY`, `DEVENV_CPUS`, `DEVENV_PIDS`), no
devices and no host folders. The host's admin can change that for a named project in
`<stack-folder>/data/project-settings.toml`. Start from
[`devenv/project-settings.example.toml`](../../devenv/project-settings.example.toml):

```toml
[projects.example]
memory = "32g"
cpus = 12
pids = 8192
devices = ["nvidia.com/gpu=all"]

[[projects.example.folders]]
host = "/srv/example/assets"
container = "/mnt/assets"
read_only = false
```

| Setting | Meaning | When left out |
| --- | --- | --- |
| `memory`, `cpus`, `pids` | The project's limits (text such as `"32g"`; a number; a whole number). Unlimited is refused | The global limit |
| `devices` | Host devices by [CDI](https://docs.docker.com/reference/cli/dockerd/#cdi-devices) name; plain `/dev/...` paths are refused | None |
| `folders` | Extra host folders: `host` and `container` are absolute paths, `read_only` is true or false | None; `read_only` is true |

**Agents can see these settings but not change them.** No MCP tool writes the file or takes such a
value, and the manager never writes it. `devenv_status(project)` shows `applied_settings` (the running
container) and `settings_on_next_rebuild` (the file now, or why it is refused).

**What is refused**, with a message that names the setting:

- a file that is not valid TOML, a setting outside `[projects.<name>]`, or an invalid project name: this
  stops creates and rebuilds of every project until it is fixed;
- in a project's section, an unknown setting or a bad value: this stops only that project;
- a container path that covers or is inside the home volume (`/home/agent`), `/etc` (host keys,
  authorized keys), `/run` (Docker socket) or another system directory. Use `/mnt/<name>`;
- a host path that covers or is inside a system directory, Docker's storage (every project's
  volumes), the manager's data folder or the Docker socket;
- a host folder inside another one that any project can write to: an agent could replace the inner
  folder with a link to somewhere else on the host.

**The running container is safe from a bad setting.** The file is checked when a create or rebuild is
requested, before the build, and again before the swap. The manager then starts a throwaway container
with the project's settings; a missing folder or device fails there, is named in the error, and the
project's container is not touched. During the swap the previous container is set aside as
`devenv-PROJECT.previous`, and put back if the new one doesn't start.

### Applying a change

1. Edit the file. It must be readable by the `agentdev` account, and only an admin should be able to edit it.
2. Have `devenv_status(project)` called and check `settings_on_next_rebuild`.
3. Have `devenv_rebuild(project)` called (approval card). Running containers never change by themselves,
   and the manager needs no restart.
4. Check that `applied_settings` in `devenv_status` shows the new values.

To undo, remove the setting (or the project's whole section) and rebuild. Files in a host folder stay
where they are. Remove a project's section when you delete the project: a later project created with
the same name would get the same access.

### Before you share a graphics chip

- The host needs a CDI specification, for example from
  `sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml` (repeat after a driver update), and
  `nvidia-ctk cdi list` must show the name used in the file.
- Docker Engine 28.3.0 and later enable CDI by default; earlier versions need
  `"features": {"cdi": true}` in the daemon's `daemon.json`. For rootless Docker that is
  `~agentdev/.config/docker/daemon.json`.
- Rootless Docker may not see the default folder
  ([moby #47676](https://github.com/moby/moby/issues/47676)). If the device is not found, put the
  specification in a folder `agentdev` can read and name it in `cdi-spec-dirs` in the same `daemon.json`.
- Restarting that Docker daemon to apply `daemon.json` interrupts every dev container; do it when no agent is working.

### Before you share a folder

- **Owner:** the folder's owner must match the id of `agent` in that project's container. The id is
  1000 if that is free in the base image, otherwise the next free one (1001 on `node` images, whose
  `node` user has 1000). Look it up with `$A docker exec devenv-PROJECT id -u agent` (`$A` as in
  [Operations](#operations)).
- **The same owner, seen from the host:** with rootless Docker the container's `agent` user is a
  subordinate uid on the host, not `agentdev`. The host uid is the start of `agentdev`'s range in
  `/etc/subuid`, plus the id in the container, minus 1. Make that uid the folder's owner (on a NAS, also
  in the export's user mapping). The manager never changes ownership.
- **Check it** once the folder is shared: `$A docker exec devenv-PROJECT stat -c %u /mnt/<name>` must
  print the same id as `id -u agent`. Check again whenever the project's base image changes: the id can
  change with it, and the agent then loses access to the folder.
- **Network storage:** when the NAS is not mounted, its mount point is an empty local folder that
  still exists, so nothing fails and files land on the local disk. Name a folder *inside* the mount,
  which is missing while the NAS is not mounted, so the rebuild reports it.
- Every agent on the project gets this access, and a writable folder has no undo: back it up.

## Previews: letting people test what an agent built

An agent starts its server inside the dev container, bound to `0.0.0.0`, and calls
`devenv_expose(project, port)` (approval card). The manager starts a small forwarder container
(`devenv-PROJECT-preview-PORT`, `alpine/socat`) on the `devenv` network that publishes
a port from `DEVENV_PREVIEW_PORTS` on `DEVENV_HOST_IP` and reaches the dev container by name, so it survives rebuilds. An
admin then puts it on the tailnet over HTTPS (root on the Paperclip host):

```sh
sudo tailscale serve --bg --https=<public port> http://<host-ip>:<preview port>
sudo tailscale serve --https=<public port> off     # remove
```

`devenv_unexpose` stops a forwarder; `devenv_status` lists each project's previews
(container port -> host port). The dev container's own address lives in agentdev's rootless
network and is not reachable from the host, which is why previews go through a forwarder.

Rebuild swaps wait only for open SSH sessions, not for servers an agent left running; those
end with the old container and must be restarted. The check matches both process names
OpenSSH uses for a session: `sshd: agent` before 9.8 and `sshd-session: agent` from 9.8 on.
The overlay installs the base image's own `openssh-server`, so the version follows the
project image (the default image, Debian bookworm, ships 9.2p1; Ubuntu 24.04 ships 9.6p1;
Debian trixie ships 10.0p1).

## Deploying the manager

1. Create the `agentdev` account with rootless Docker, and copy `devenv/` to a stack folder in
   it (for example `~agentdev/stacks/devenv`).
2. Copy `devenv/.env.example` to `.env` there and fill in `DEVENV_TOKEN`, `DEVENV_HOST_IP`,
   `DEVENV_MANAGER_PORT`, `DEVENV_PORTS` and `DEVENV_PREVIEW_PORTS` ([Configuration](configuration.md#devenv-manager-devenv)).
   `.env` is git-ignored; keep the token in Paperclip secrets too.
3. `docker compose up -d --build` as `agentdev`.

## Operations

```sh
# as an admin on the Paperclip host
A="sudo -u agentdev env XDG_RUNTIME_DIR=/run/user/<agentdev-uid> DOCKER_HOST=unix:///run/user/<agentdev-uid>/docker.sock"
$A docker compose --project-directory <stack-folder> ps                      # manager
$A docker ps --filter label=devenv.project                                   # dev containers
sudo cat <stack-folder>/data/logs/<project>.log                              # build log
sudo cat <stack-folder>/data/state.json                                      # ports, status, installs
```

### Upgrading the manager

Dev containers are not part of the manager's compose stack, so recreating the manager leaves them
running, with their open sessions. The commands use `$A` from above.

1. **Check that no work is running.** `devenv_status` must show no project as `queued`, `building`,
   `waiting for agent sessions to end` or `starting`: that work runs inside the manager and would be lost.
2. **Check `.env` before copying anything.** It must set these four, with the values the installation
   already uses:

   | Setting | If it is missing or empty, `compose.yaml` uses |
   | --- | --- |
   | `DEVENV_HOST_IP` | `127.0.0.1` |
   | `DEVENV_MANAGER_PORT` | `8780` |
   | `DEVENV_PORTS` | `24000-24099` |
   | `DEVENV_PREVIEW_PORTS` | `24100-24199` |

   Nothing warns you about a missing one (only `DEVENV_TOKEN` is required). The manager then moves to the
   default address or port, where Paperclip may not reach it. Running dev containers stay where they are,
   but a rebuilt one moves to the default address (it keeps its port), and new ones and new previews get the
   default address and port ranges. An `.env` from an older version may hold only the token. Read the
   current values from the running installation:

   ```sh
   $A docker compose --project-directory <stack-folder> ps manager      # PORTS: <host-ip>:<manager-port>->8780/tcp
   $A docker compose --project-directory <stack-folder> exec -T manager env \
     | grep -E '^DEVENV_(HOST_IP|PORTS|PREVIEW_PORTS)='
   $A docker ps --filter label=devenv.project                           # ports in use, and uptimes to compare later
   ```

   If the running manager doesn't list a setting, it is using its built-in default or is older than the setting.
   For a new port range, choose one that is free on the host and doesn't overlap the others.
3. **Keep a way back:** `$A docker tag kb-devenv:latest kb-devenv:previous`, and copy the stack folder's
   `compose.yaml`.
4. **Copy `devenv/`** to the stack folder, keeping `data/` and `.env`. Compare `.env` with the new
   `.env.example` for settings added since.
5. **Check the result before starting.** This prints the configuration with `.env` filled in:

   ```sh
   $A docker compose --project-directory <stack-folder> config | grep -v DEVENV_TOKEN
   ```

   `host_ip` and `published` under `ports`, and `DEVENV_HOST_IP`, `DEVENV_PORTS` and `DEVENV_PREVIEW_PORTS`
   under `environment`, must be the values from step 2. Without the `grep`, the output **includes the
   token**: don't paste it into a task, chat or log.
6. **Start it:** `$A docker compose --project-directory <stack-folder> up -d --build`. Don't restart
   the Docker daemon.
7. **Check the result after starting:**
   - `$A docker compose --project-directory <stack-folder> ps` shows the manager on the same address and
     port, and `healthy` (it can say `starting` for the first half minute);
   - `$A docker ps --filter label=devenv.project` shows the dev containers with their old uptime and ports;
   - `devenv_status`, called from Paperclip, answers.

If a project shares host folders and its base image changed, also check
[the folder's owner](#before-you-share-a-folder) after that project's next rebuild.

To go back: restore `compose.yaml`, run `$A docker tag kb-devenv:previous kb-devenv:latest`, then
`$A docker compose --project-directory <stack-folder> up -d --no-build`. An older manager ignores
`project-settings.toml`; containers keep their settings until they are next rebuilt.

If the manager stopped in the middle of a swap, a project may have only a stopped
`devenv-PROJECT.previous`. Put it back with `$A docker rename devenv-PROJECT.previous devenv-PROJECT`
and `$A docker start devenv-PROJECT`.

After changing the published address or ports, check both
the manager connection and each project's SSH environment in Paperclip.

A project created without its own key uses the shared fallback key (`DEVENV_PUBKEY`). Give it
its own key and remove the fallback when nothing needs it.
