---
type: Work Item
id: "0010-19"
epic: "0010"
title: "Per-project limits, devices and host folders"
description: "The host's admin can give a project's dev container its own limits, CDI devices such as a graphics chip, and extra host folders, in a file that no MCP tool can change."
tags: [work-item]
status: draft
kind: story
work_status: in_review
priority: medium
depends_on: []
links: 
  github: ""
  jira: ""
  paperclip: "CEN-235"
generated: 
  by: claude-code/opus-5.6
  at: 2026-12-30T21:57:26Z
---

# 0010-19: Per-project limits, devices and host folders

Part of [epic 0010](../epic.md) ([plan](../plan.md)).

## What and why

Every dev container got the same limits and no device or extra folder. Some projects need more: a
design agent needs a graphics chip and long-term storage on a NAS. The host's admin can now set a
project's limits, CDI devices and host folders in `project-settings.toml` in the manager's data folder.
This widens what a container can reach, so agents can see the settings but not change them.

## Acceptance criteria

- [x] An admin can set memory, CPU and process limits, CDI devices and host folders for a named
      project; they apply on create and on rebuild
- [x] No MCP tool can change or widen them; `devenv_status` shows what is applied and what comes next
- [x] A missing file, or a project that is not in it, gives the same container as before
- [x] A broken file, an unknown setting, a relative path and a protected path are refused with a clear
      message before the running container is touched
- [x] A missing device or folder is named in the error, and the previous container is kept or restored
- [x] Tests; docs in [Agent dev environments](../../../../environments/agent-dev-environments.md),
      [Configuration](../../../../environments/configuration.md) and `devenv/README.md`

## Notes

- **Not tested with real hardware or mounts.** The tests fake Docker, because dev containers have none.
  The host's admin tests the graphics chip and real folders after deployment.
- TOML, because admins can comment it, it refuses duplicate settings, and Python reads it without a
  new dependency.
- Beyond the request: host paths are protected too (Docker's storage, the manager's data, sockets,
  system directories), and so are folders inside a writable shared folder, where an agent could plant a link.
- Folders inside `/home/agent` are refused because the container's start script changes the ownership
  of everything below it.
- Folders use `--mount`, which fails on a missing host folder; `-v` would silently create it.
- Every project's swap now sets the previous container aside instead of removing it first. The
  container's own `docker run` arguments are unchanged for projects without settings.
