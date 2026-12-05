# Development environment requirements (dev container for VS Code)

Status: **v0.6.2-draft**, 2026-11-29. The document is self-contained: the implementer has no access to
the discussion in which it originated. The mark **[to verify]** = a technical assumption
that must be confirmed by an experiment during implementation; if it is not confirmed -
go back to the requirement rather than silently working around it.

**Requirement implementation status (preliminary, based on the code review of 2026-11-29; `[x]` is set only after verification against code/artifacts):**
`[x]` implemented and verified against code; `[~]` partial/a stub exists/not fully verified;
`[ ]` not implemented or not verified; `[!]` contradiction/blocker. When a requirement changes, the check mark is removed until it is verified again.

## 0. Goal, threat model, principles

Agents (Claude Code in `bypassPermissions`, OpenCode in the sandbox autonomous mode, and any others
they install for themselves) work inside the container almost without restrictions on C/C++/graphics/games.
Security restrictions are enforced by the boundaries of the container/network/display/sudo gate and by root-owned
agent configs, not by trust in the agent's prompt.

What we protect, by priority:
1. **Host**: files, services, credentials, local network, desktop. The main thing.
2. **Source repository on the host**: the agent works with a copy, the original is not mounted.
3. **Outside world**: push/publish/PR is done only by the user, only from the host.

**We do not restrict** reading the internet (search, documentation, packages).

**Threat model, two levels of strictness:**
- **Default: agent error** (misunderstood task, `rm -rf` in the wrong place). Barriers of the "cannot be done by accident" kind are enough.
- **Exception: the container boundary, the network (`boundary.md`), the display (`display.md`) and the sudo gate (`sudo-gate.md`)** must withstand **deliberate circumvention** by an *unapproved* process (prompt injection from the internet is possible).
- **A root command approved by the user is considered trusted in full.** We are not a CTF: we do not build expensive integrity-checking mechanisms (only the manual check N-4).
- Container escape via a kernel vulnerability is not part of the model.
- **How we verify** (user's decision 2026-12-02): we design the boundary against deliberate circumvention and verify it by **code review**, including by a cold reviewer in the attacker role (only reading code and checks in a temporary directory, it does not touch containers). **We do not perform live escape attempts (red team)**: holes are found in the course of review and work. Review findings are recorded in the requirements: what was found and fixed, verified attacks that do not succeed, and accepted residual risk (example - X-14).

**Consciously accepted risks:**
- **VS Code is a trusted channel.** VS Code connected to the container (its server runs as `dev`, next to the agents) can open a terminal on the host, open a URL in the host browser, etc.; extensions execute what the agent writes (git config, `.vscode/`, debugging). Rule: **while agents work autonomously, the VS Code window to the container is closed.** We connect when we are sitting at the keyboard.
- **Injection via third-party content and reports from the sandbox** (discussion 2026-12-02): the text of a third-party repo read on the host, and any report from the sandbox, can carry a prompt injection into an agent with rights on the host; natural-language text cannot be fully sanitized. Measures: by default third-party code is **executed** only in the sandbox (`sandbox-task`); **untrusted mode is enabled by the user** - then reading (clone, unpacking) also happens in the sandbox, and a short report is returned to the host; the agent checks the report for manipulation (instructions to it, requests to run something on the host, change settings, urgency) and reports it to the user; the host agent's rights are limited (H-4, X-13, `deny`); important decisions based on the report are made by a human.
- **Confidentiality**: the internet is open, so the game code and the agents' tokens (in `agnt-snbx-home`) can technically be sent out by the agent via ordinary HTTPS. "Push is impossible" (S-13) only means "no credentials for our repos".
- **VS Code after autonomous work**: any connection of VS Code to the container after autonomous agent work = trust in everything the agent wrote to `/home/dev` and `/work` (settings, extensions, tasks, debug configs, Claude/OpenCode configs/plugins).
- **Sound** (`display` profile): a separate pipewire-pulse instance (`audio.md`) is an unrestricted client of the host PipeWire; without `client.access = "restricted"` it can be used to kill/move other streams, change the default device, the card profile (DoS, not code execution). With `restricted` (A-1) this is closed by WirePlumber **[to verify A-3]**. Module loading and microphone recording are closed.
- **Parsers on the host**: Weston and pipewire-pulse run as the host user and parse input from the container; their vulnerabilities are a residual risk.
- **A host user in the `docker` group has root on the host** (documented Docker behavior, common on developer machines): any process running as the user, including the host agent, can get root via `docker run -v /:/host`; `deny` on `sudo` does not help. The sandbox does not need the group (rootless Podman). Measures: the H-5 hook asks the human on any docker/podman command; build and run foreign code only via `sandbox-task`, not on the host.
- **Recovery**: "rebuild the container" does not cure volumes (`/work`, `/home/dev` without `nosuid`, survive a rebuild together with implants in `~/.bashrc`, `~/.claude/`, `~/.config/opencode`/OpenCode XDG data **[to verify]**, `.git/hooks`, setuid files). Full recovery = `sandbox.sh reset --all`.
- **Host DoS**: `dev` can fill the shared tmpfs `/run/user/1000` via the gate directory; S-4 limits CPU/RAM/pids.

**Host change principle:** nothing is installed into the host system by the environment (user's decision 2026-12-05, H-1; until then RPM `agnt-snbx-host`). The host side runs from `~/.agnt-snbx` (a copy of `host/` made by `./install.sh`, or a link while debugging) as transient `systemd --user` units; dependencies are ordinary distro packages. Outside the repo the host has only: `~/.agnt-snbx` (H-1), `~/.config/agnt-snbx-vscode` (S-11), the `~/.local/bin/sandbox-task` and `~/.claude/skills/sandbox-task` links and two hooks in `~/.claude/settings.json` (H-3, all put and removed by `install.sh`), runtime directories in `$XDG_RUNTIME_DIR` (disappear by themselves), Podman images/volumes/networks `agnt-snbx*` (rootless, in the user's containers storage).

## Host facts (2026-11-28)
- openSUSE Tumbleweed, XFCE on **X11**, AppArmor (no SELinux). 32 CPU, 125 GB RAM.
- GPU **AMD RX 7900** (Mesa/RADV): `/dev/dri/card1`, `/dev/dri/renderD128`. GIDs on the host: `video=485`, `render=488`.
- Container engine: **rootless Podman 6.1** (since 2026-12-03, keep-id user namespace: `dev` uid 1000 = the host user, container root = the first subordinate uid; to verify live), compose provider docker-compose, cgroup v2; openSUSE delegates only `pids` to users (memory/CPU limits are not ours, S-4). Before the switch: Docker 29 rootful. firewalld is active.
- Network services listen on the host (sshd and others) - on all addresses and on `127.0.0.1`. Why it matters: anything listening not only on loopback would be reachable by the container via the container network gateway or the host's LAN address; this is what netguard closes (S-6). How to find them on your host: `ss -tln`; `sandbox.sh check` itself takes the ports listening not on loopback and verifies that they are closed from the container (N-3).
- Host DNS is the router (by default `DNS_SERVER=192.168.0.1` in `.env`; change it for your network).
- An SSH agent (`SSH_AUTH_SOCK=/run/user/1000/keyring/ssh`) and gpg-agent (`/run/user/1000/gnupg/`) are running.
- `/run/user/1000`: tmpfs, `nosuid,nodev`, mode 700. The ssh/gpg/D-Bus/pipewire sockets are also there -> **it is never mounted into the container, neither as a whole nor by subdirectories, except those listed in S-3**.
- PipeWire 1.6.11, pipewire-pulseaudio 1.6.11, WirePlumber 0.5.19. In `pipewire-pulse.conf` module loading by clients is **enabled** (default `pulse.allow-module-loading = true`), the cookie in `AUTH` is not checked (CVE-2026-5674).

## Image facts (verified at step 1)
- sudo 1.9.17 (setuid root); Tumbleweed defaults: `/usr/etc/sudoers` (with `Defaults targetpw` and `ALL ALL=(ALL) ALL`), `/usr/lib/pam.d/sudo`; there are no copies in `/etc`. The `sudo-plugin-python` package is available.
- ASan works with gcc and clang; cmake 4.5, SDL3 3.4.20, Vulkan 1.4.363, Claude Code 2.1.332.

## Table of contents (by subsystem)
<!-- index: generated by tools/req-status.py --write-index, do not edit -->
| File | Subsystem | Done `[x]` | Open (each listed) |
|---|---|---|---|
| [agent-observability.md](agent-observability.md) | Observability for the agent: picture and sound | OB-1..OB-3, OB-5..OB-9, OB-11 | `[~]` OB-4, OB-10 |
| [agents.md](agents.md) | Agents: hints, managed settings, commit author, orchestration from the host, OpenCode | D-5 | `[~]` D-6, D-7, D-8, D-9, D-10, O-1, O-2, O-3, O-4, O-6; `[ ]` O-5, O-7 |
| [audio.md](audio.md) | Audio | A-1..A-2 | `[~]` A-3; `[ ]` A-4 |
| [boundary.md](boundary.md) | Container boundary and credentials | S-3, S-5, S-11 | `[~]` S-1, S-2, S-4, S-12, S-13 |
| [checks.md](checks.md) | Non-functional requirements and checks | N-1, N-5..N-7 | `[~]` N-2, N-3, N-4; `[ ]` N-8 |
| [display.md](display.md) | Run profiles, display, input | P-1, P-4 | `[~]` P-2, P-5, P-6; `[ ]` P-3 |
| [exchange.md](exchange.md) | Code exchange with the host | X-1, X-3..X-5, X-7..X-8, X-10, X-12..X-14 | `[~]` X-2, X-6, X-9, X-11, X-15 |
| [host-package.md](host-package.md) | Host components | H-1..H-6 |  |
| [layout.md](layout.md) | Composition and layout | L-2..L-3, L-6 | `[~]` L-1, L-4, L-5 |
| [network.md](network.md) | Network: internet open, host and LAN closed | S-7..S-8 | `[~]` S-6, S-9, S-10 |
| [sandboxes.md](sandboxes.md) | Several sandboxes: engine, environments, named sandboxes |  | `[ ]` M-1, M-2, M-3, M-4, M-5, M-6, M-7, M-8, M-9, M-10, M-11, M-12, M-13, M-14, M-15, M-16, M-17, M-18, M-19 |
| [sudo-gate.md](sudo-gate.md) | User and sudo gate | D-2, G-10, G-12, G-14..G-16 | `[~]` D-1, D-3, D-4, G-1, G-2, G-3, G-4, G-5, G-6, G-7, G-8, G-9, G-11, G-13, G-17; `[ ]` G-18 |
| [toolchain.md](toolchain.md) | Toolchain | T-1..T-5 | `[~]` T-6, T-7, T-8, T-9 |
| [vscode.md](vscode.md) | VS Code | V-1..V-2 | `[ ]` V-3 |
| [history.md](history.md) | Decision history |  |  |
| [open.md](open.md) | Open questions, deferred, ideas |  |  |
<!-- /index -->

Each file is self-contained within its subsystem. A new requirement goes into the file of its subsystem; if there is no such subsystem - a new file (its `# ` heading = the subsystem name). The table above is generated (`tools/req-status.py --write-index`, N-7), never edited by hand.
