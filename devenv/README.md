# devenv manager

Per-project dev containers for AI agents, used through Paperclip's **SSH execution
environment**. See epic 0010 in `docs/work/` and `docs/environments/agent-dev-environments.md`.

- Holds **no GitHub credential and never clones**. Paperclip's SSH environment syncs the
  project worktree into the container on every run. `devenv_create` starts the project from
  `kbdevenv/default/`; `devenv_rebuild` then builds the `.devcontainer/` (image or Dockerfile
  build, with target and args) from that synced worktree. The container is swapped only once no
  agent session is running in it.
- **Previews:** `devenv_expose` publishes an app port through a small forwarder container on
  `DEVENV_HOST_IP`, using a port from `DEVENV_PREVIEW_PORTS`; an admin serves it on the tailnet
  (`tailscale serve`).
- **Per-project SSH keys:** `devenv_create` takes the public key; the agent stores the private
  half in Paperclip through an approved secret proposal.
- Adds the **agent overlay** (`kbdevenv/overlay/`): sshd (key-only, user `agent`, no sudo),
  git, tar, node and the `claude` CLI.
- Runs one container per project with sshd on `DEVENV_HOST_IP:<port>` (a port in `DEVENV_PORTS`), a
  persistent home volume, a stable host-key volume, and memory, CPU and pids limits.
- **Per-project settings:** the host's admin can give a named project its own limits, CDI devices
  (a graphics chip) and extra host folders in `data/project-settings.toml` (see
  `project-settings.example.toml`). No MCP tool can change them; `devenv_status` shows them. A bad
  setting, or a missing device or folder, is reported and the project keeps its container.
- Exposes MCP tools behind a bearer token: `devenv_status` (read), `devenv_create`,
  `devenv_rebuild`, `devenv_install` (system packages; approval in Paperclip), `devenv_expose` /
  `devenv_unexpose` (previews), `devenv_stop`, and `devenv_delete` (destructive).

Deploy: copy `.env.example` to `.env` (git-ignored), fill it in, then `docker compose up -d --build`.
Every setting is listed in `docs/environments/configuration.md`.

Upgrade: **check `.env` first.** It must set `DEVENV_HOST_IP`, `DEVENV_MANAGER_PORT`, `DEVENV_PORTS` and
`DEVENV_PREVIEW_PORTS` to the values the installation already uses. For a missing one, the default in
`compose.yaml` applies without a warning, so the address or ports can change and Paperclip can lose the
manager. Follow "Upgrading the manager" in `docs/environments/agent-dev-environments.md`: it has the
checks before and after starting, and the way back.

Runs as the isolated `agentdev` account (its own rootless Docker), so agents' builds cannot
reach Paperclip, its database or its secrets.

Tests (need Python 3.12):
`docker run --rm -v "$PWD:/src" -w /src python:3.12-slim sh -c "pip -q install pytest && PYTHONPATH=. python -m pytest -q tests"`
