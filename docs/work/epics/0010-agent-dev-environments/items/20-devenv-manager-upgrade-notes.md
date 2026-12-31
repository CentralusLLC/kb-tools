---
type: Work Item
id: "0010-20"
epic: "0010"
title: "Upgrade notes for the devenv manager"
description: "The devenv manager's upgrade steps say which .env settings to check first, how to check the result, and which id must own a shared host folder."
tags: [work-item]
status: stable
kind: chore
work_status: done
priority: low
depends_on: []
links: 
  github: "#11"
  jira: ""
  paperclip: "CEN-245"
generated: 
  by: claude-code/opus-5.6
  at: 2026-12-31T04:23:22Z
---

# 0010-20: Upgrade notes for the devenv manager

Part of [epic 0010](../epic.md) ([plan](../plan.md)).

## What and why

`compose.yaml` reads the manager's address and ports from `.env` since 0010-13. An installation whose
`.env` held only the token would have moved to `127.0.0.1` on upgrade, out of Paperclip's reach; its admin
noticed in time. The upgrade steps didn't mention it. They now do, with checks before and after starting,
and the shared-folder notes say which id must own the folder.

## Acceptance criteria

- [x] The upgrade steps say to check the four address and port settings in `.env`, and what happens when
      they are missing
- [x] They say how to check the result before starting (and that the output includes the token) and after
- [x] The shared-folder notes say which id must own the folder, and to check again when the base image changes
- [x] The notes agree with `compose.yaml`, `.env.example` and
      [Configuration](../../../../environments/configuration.md); no real addresses, ports or names

## Notes

- The steps extend the existing procedure in
  [Agent dev environments](../../../../environments/agent-dev-environments.md#upgrading-the-manager);
  `devenv/README.md` has the warning and points there, so the steps exist once.
- Documentation only. The commands were not run, because dev containers have no Docker.
