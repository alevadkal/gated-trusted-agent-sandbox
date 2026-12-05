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

**Open requirements** (ID, what it is, what is left; dependency order and graph:
`tools/req-status.py`, [deps.dot](deps.dot)):

- `[~]` **OB-4** Frame-by-frame debugging without code changes ([agent-observability.md](agent-observability.md)). Left: renderdoc frame capture unsolved (no Vulkan-on-Wayland, no keyboard-less trigger); decide X11/Xvfb path or accept apitrace.
- `[~]` **OB-10** Input for the agent ([agent-observability.md](agent-observability.md)). Left: record/replay in the game itself belongs to the game repo; environment side done.
- `[~]` **D-6** The author of agents' commits = the host user ([agents.md](agents.md)). Left: live: container git config has only user.name/email equal to the host; an agent commit has that author. After: N-8.
- `[~]` **D-7** Orchestration from the host ([agents.md](agents.md)). Left: no safe command yet (open.md "D-7 without bare docker exec"): fixed-target command for `claude -p` with a hook, injection review of the report; manual via `shell` until then.
- `[~]` **D-8** The sandbox as the host agent's workplace ([agents.md](agents.md)). Left: inner-agent half and end-to-end host -> sandbox -> result cycle under Podman. After: D-7, X-11, X-6.
- `[~]` **D-9** A cheap path for an agent that only uses the sandbox tools ([agents.md](agents.md)). Left: repeat the fresh-session test with the renamed `sandbox-task` skill.
- `[~]` **D-10** Third-party AI providers -- legal risks for the user ([agents.md](agents.md)). Left: check the warning text is in the rebuilt image and loaded into the sessions. After: O-4.
- `[~]` **O-1** OpenCode is installed into the image ([agents.md](agents.md)). Left: version still current at the next build; build on the Podman path after the base/dev split. After: N-8.
- `[~]` **O-2** OpenCode config in the image, root-owned ([agents.md](agents.md)). Left: test that a project `opencode.json` in `/work` cannot weaken the system policies (`opencode debug config`). After: O-1.
- `[~]` **O-3** Prohibition of push/publish/external side effects ([agents.md](agents.md)). Left: a real OpenCode session trying `git push` is blocked; record bypasses covered by S-13 and the network. After: O-2, S-13.
- `[~]` **O-4** Instructions for the OpenCode agent ([agents.md](agents.md)). Left: prove in a real OpenCode session that AGENTS.md reaches the prompt. After: O-1.
- `[ ]` **O-5** OpenCode does not weaken the sudo gate ([agents.md](agents.md)). Left: OpenCode `sudo` goes through the gate; `check` scans OpenCode config/XDG dirs for sockets, tokens, bypass instructions. After: O-2, S-13.
- `[~]` **O-6** Checking OpenCode in N-3/N-4 ([agents.md](agents.md)). Left: compare the version with the pin, deny/policy files with the image reference, scan XDG dirs for credentials. After: O-1, O-2.
- `[ ]` **O-7** OpenCode documentation ([agents.md](agents.md)). Left: README section: running OpenCode, config/logs, updating the pin, differences from Claude Code. After: O-1, O-2, O-3.
- `[~]` **A-3** N-3 checks (profile display): pactl load-module module-null- ([audio.md](audio.md)). Left: live `check` in `display` under Podman; confirm `pactl kill-client` and `paplay` cases are covered. After: N-8.
- `[ ]` **A-4** Fallback options ([audio.md](audio.md)). Left: fallback only if A-3 fails; close as not needed once A-3 passes. After: A-3.
- `[~]` **S-1** Agents run only in the container. The main way: sandbox.sh s ([boundary.md](boundary.md)). Left: live: `shell`/`task shell` run as `dev` under Podman, recorded. After: N-8.
- `[~]` **S-2** No privileged. No container engine socket (docker or podman) ([boundary.md](boundary.md)). Left: live `check` under Podman confirming caps, no engine socket, seccomp/AppArmor defaults. After: N-8.
- `[~]` **S-4** Limits: pids_limit (dev 8192, task 4096, in .env) and oom_sc ([boundary.md](boundary.md)). Left: `check` reads `pids.max` and `oom_score_adj` and compares with `.env`; live under Podman. After: N-8.
- `[~]` **S-12** check-sandbox.sh as dev checks (including with VS Code attac ([boundary.md](boundary.md)). Left: add `ssh-add -l`, `gpg -K`, `~/.docker/config.json` to `check-sandbox.sh` (open.md Checks); live with VS Code attached. After: N-8.
- `[~]` **S-13** The container has no tokens for git hostings and registries ([boundary.md](boundary.md)). Left: add a token scan to `check` (`~/.git-credentials`, `gh/hosts.yml`, `.npmrc`, `.pypirc`, `GH_TOKEN`/`GITHUB_TOKEN`...). After: S-12.
- `[~]` **N-2** sandbox.sh: up [headless|display], down, stop-host, shell, r ([checks.md](checks.md)). Left: live run of each subcommand under Podman. After: N-8.
- `[~]` **N-3** check-sandbox.sh as dev, without sudo: no engine socket (doc ([checks.md](checks.md)). Left: live `check` under Podman incl. the manual `sudo true` -> window -> Deny step. After: N-8.
- `[~]` **N-4** sandbox.sh check additionally runs as root (podman exec -u 0 ([checks.md](checks.md)). Left: rebuild under Podman (new reference.sha256, setuid.txt), then live `check`. After: N-8.
- `[ ]` **N-8** Live verification pass after the Podman switch ([checks.md](checks.md)). Left: `. Left: prepare the pass as one automated script in `tests/manual/` (N-6), the user runs it.
- `[~]` **P-2** [to verify]: Vulkan (RADV) and GL (EGL) in the container ren ([display.md](display.md)). Left: experiment: Vulkan/GL frames via Weston linux-dmabuf without CPU copies, frame rate/vsync vs native.
- `[ ]` **P-3** X-only clients (if needed): rootful Xwayland inside the cont ([display.md](display.md)). Left: deferred (open.md): Xwayland inside the container if needed.
- `[~]` **P-5** Input ([display.md](display.md)). Left: gamepads deferred (open.md: `devices:` mechanism); keyboard and mouse verified 2026-11-30.
- `[~]` **P-6** Task container `agnt-snbx-task` ([display.md](display.md)). Left: live `task up` + `task check` under Podman recorded. After: N-8.
- `[~]` **X-2** Transport: remote sandbox = ext::podman exec -i -u dev agnt- ([exchange.md](exchange.md)). Left: live `init`/`push`/`fetch` round trip under Podman. After: N-8.
- `[~]` **X-6** rsync ([exchange.md](exchange.md)). Left: live `pull-files`: no symlinks, setuid stripped, bad paths rejected; rsync >= 3.4. After: X-2.
- `[~]` **X-9** sandbox.sh init: git init /work/main as dev + push. sandbox ([exchange.md](exchange.md)). Left: live `init` -> `reset` (fetch first, volume recreated) -> `reset --all`. After: X-2.
- `[~]` **X-11** `sandbox.sh put-files [--task] [--force] <host directory> [n ([exchange.md](exchange.md)). Left: live `put-files` for dev and `--task`: name validation, `--force`, owner, no symlinks/setuid. After: X-6.
- `[~]` **X-15** Live test of D-9 (2026-12-02) ([exchange.md](exchange.md)). Left: confirm `sandbox-task help`/skill text after Podman; decide on `--allow-root` for system packages (open.md).
- `[~]` **L-1** Two repositories ([layout.md](layout.md)). Left: live `init/push/fetch --env` under Podman; superseded by M-3 (`--env` dropped). After: N-8.
- `[~]` **L-4** Layout of /work (owner dev): /work/main -- the main git repo ([layout.md](layout.md)). Left: live: `/work/main` and `/work/trees` exist in dev. After: N-8.
- `[~]` **L-5** Lifecycle -- only `sandbox.sh` ([layout.md](layout.md)). Left: live under Podman: relogin (stopped dev) and `up` after a host reboot. After: N-8.
- `[~]` **S-6** iptables in the netguard netns, only the filter table (the n ([network.md](network.md)). Left: live `check` with the rebuilt netguard under Podman; confirm the iptables-legacy backend works next to netavark. After: N-8.
- `[~]` **S-9** DNS: dns: [${DNS_SERVER}] on netguard (default 192.168.0.1) ([network.md](network.md)). Left: live: DNS resolves, gateway:53 open, other gateway ports closed. After: S-6.
- `[~]` **S-10** "Host ip:port" exceptions -- a list in the netguard config, ([network.md](network.md)). Left: one live test: `ALLOW_HOST` opens only the given ip:port. After: S-6.
- `[ ]` **M-1** Terms ([sandboxes.md](sandboxes.md)). Left: terms used consistently in code and docs once the M-17 rewrites are done. After: M-17.
- `[ ]` **M-2** Engine install ([sandboxes.md](sandboxes.md)). Left: `install.sh` copies the whole engine and records the source path; `check` WARN; offline test M-19.
- `[ ]` **M-3** The engine is developed in an ordinary sandbox ([sandboxes.md](sandboxes.md)). Left: drop `--env` (`/work/env`, X-10) once the engine itself lives in a sandbox. After: M-16.
- `[ ]` **M-4** Sandbox directory, created by a script ([sandboxes.md](sandboxes.md)). Left: `agnt-snbx new` creating `DIR` (`agnt-snbx.conf`, generated `.env`, `.gitignore`, `sandbox-out/`), refusal of `DIR` inside `REPO`. After: M-5.
- `[ ]` **M-5** Name = sandbox ID ([sandboxes.md](sandboxes.md)). Left: derive every host-side name from `NAME` in compose, CLI and gate; labels; name validation with offline test (interpolation verified by the spike).
- `[ ]` **M-6** Registry ([sandboxes.md](sandboxes.md)). Left: registry, re-point with confirmation, `rm`, `--uninstall` refusal, refusal texts; offline tests. After: M-4.
- `[ ]` **M-7** git-style CLI ([sandboxes.md](sandboxes.md)). Left: `agnt-snbx` CLI: walk-up to `agnt-snbx.conf`, `-C DIR`, per-sandbox and engine-wide subcommands, link in `~/.local/bin`. After: M-4, M-6.
- `[ ]` **M-8** Image contract ([sandboxes.md](sandboxes.md)). Left: contract document extracted from the current image and scripts (implementation step 2); `check` verifies it.
- `[ ]` **M-9** Distro-specific code only in environment recipes ([sandboxes.md](sandboxes.md)). Left: move distro-specific code into `environments/` and per-base adapters; offline grep test. After: M-8, M-10.
- `[ ]` **M-10** Where environments live and how images are built ([sandboxes.md](sandboxes.md)). Left: `environments/tumbleweed`, engine-appended final stage (gate parts, hints, harden), image tags, task image on the same final stage. After: M-8.
- `[ ]` **M-11** Agent harnesses are pluggable ([sandboxes.md](sandboxes.md)). Left: harness adapter boundary; hints rendered from one source; harness checks from the adapter. After: M-8.
- `[ ]` **M-12** Several sandboxes up at the same time, in the unprivileged ` ([sandboxes.md](sandboxes.md)). Left: parallel `headless` run with per-sandbox `VNC_PORT`; `stop-host` for all sandboxes. After: M-5, M-13.
- `[ ]` **M-13** Gate per sandbox ([sandboxes.md](sandboxes.md)). Left: one gate unit per sandbox (directory, container, window text with the sandbox name, `GATE_UI` from the config). After: M-5.
- `[ ]` **M-14** Isolation between sandboxes ([sandboxes.md](sandboxes.md)). Left: `check` proves other sandboxes unreachable from inside; S-3 mount check by container target. After: M-12.
- `[ ]` **M-15** Task container stays one, shared ([sandboxes.md](sandboxes.md)). Left: confirm the task container names and image are untouched by the renames. After: M-5.
- `[ ]` **M-16** Migration of the current sandbox ([sandboxes.md](sandboxes.md)). Left: migration of the current sandbox to `ourgame` (volumes, remote, VS Code profile), old resources removed after the user's check. After: M-7, M-12, M-13.
- `[ ]` **M-17** Rows of other files to rewrite ([sandboxes.md](sandboxes.md)). Left: rewrite the listed rows of other files as each step lands. After: M-16.
- `[ ]` **M-18** Host agent hooks ([sandboxes.md](sandboxes.md)). Left: `task-hook` and `ask` rules for `agnt-snbx`. After: M-7.
- `[ ]` **M-19** Tests ([sandboxes.md](sandboxes.md)). Left: offline tests per step; automatic two-sandbox test run by the user. After: M-7, M-12, M-14.
- `[~]` **D-1** A single user dev (uid/gid 1000) for agents and VS Code. sud ([sudo-gate.md](sudo-gate.md)). Left: add checks for NOSETENV/empty env_keep (`sudo -l`) and a locked root password; setuid part already in `check`. After: N-8.
- `[~]` **D-3** The container is disposable; what survives a rebuild - L-3, ([sudo-gate.md](sudo-gate.md)). Left: README says what survives a rebuild; one rebuild test (files in `/work` and `/home/dev` survive, changes outside are gone). After: N-8.
- `[~]` **D-4** Agent login inside the container, stored in agnt-snbx-home ([sudo-gate.md](sudo-gate.md)). Left: live: Claude and OpenCode logins survive a rebuild; confirm OpenCode V2 XDG paths are under `/home/dev`. After: N-8.
- `[~]` **G-1** The control point is a sudo approval plugin ([sudo-gate.md](sudo-gate.md)). Left: checks: caller's PYTHONPATH/PYTHONHOME ignored, `sudoedit` denied, `sudo -l`/`-v` do not reach the plugin; drop the pam_exec fallback text. After: N-8.
- `[~]` **G-2** Data for the decision: argv, basename(argv[0]) (exactly sudo ([sudo-gate.md](sudo-gate.md)). Left: offline test of `_chain` (`/proc` exe, `?[pid]` fallback) and of sudoedit denial. After: G-3.
- `[~]` **G-3** Auto-deny ([sudo-gate.md](sudo-gate.md)). Left: offline table test of `_auto_checks` for every rule (non-ASCII, lengths, options, shells/interpreters, realpath, owner, writable ancestor).
- `[~]` **G-4** The gate plugin (lists, limits, timeouts - constants at the ([sudo-gate.md](sudo-gate.md)). Left: live N-4 run on the rebuilt image showing plugin/sudoers/sudo.conf/managed settings unmodified; decide on the PAM config hash. After: N-4.
- `[~]` **G-5** Request ([sudo-gate.md](sudo-gate.md)). Left: offline test of request writing (O_EXCL/O_NOFOLLOW, rename, 128-bit nonce, printable reason from user_env). After: G-3.
- `[~]` **G-6** Waiting ([sudo-gate.md](sudo-gate.md)). Left: live sequence: allow, timeout (short `SUDO_GATE_TIMEOUT`), daemon-rejected request = immediate deny, hint on each deny. After: G-9.
- `[~]` **G-7** Auto-deny is notified ([sudo-gate.md](sudo-gate.md)). Left: check of timeout and gate-error hints and the `.denied` format; test that HINTS match the requirement text. After: G-6.
- `[~]` **G-8** Directories ([sudo-gate.md](sudo-gate.md)). Left: live: tmpfs nosuid,nodev, requests rw / answers ro, orphaned-dir detection after relogin and `up` recreating dev. After: N-8.
- `[~]` **G-9** File checks ([sudo-gate.md](sudo-gate.md)). Left: offline daemon test of request-file checks (symlink, FIFO, wrong owner, nonce mismatch) and immediate deny; live owner check under Podman.
- `[~]` **G-11** Window ([sudo-gate.md](sudo-gate.md)). Left: short manual run: Enter/Esc/close = deny, Stop button, position/topmost over Weston, reason row incl. `(none given)`. After: N-8.
- `[~]` **G-13** Manual pause ([sudo-gate.md](sudo-gate.md)). Left: daemon test with a fake engine: freeze/thaw flag, deny pending at start, old answers removed, pause failure = deny, junk in requests/.
- `[~]` **G-17** Mode ([sudo-gate.md](sudo-gate.md)). Left: the user runs `tests/manual/gate-console-only.sh` (after `./install.sh`), PASS recorded in history.md.
- `[ ]` **G-18** Agent reviewers - architecture only, not implemented ([sudo-gate.md](sudo-gate.md)). Left: deferred (open.md): scanner/decider agents later; keep the hooks (`show --json` untrusted, `by` field).
- `[~]` **T-6** VS Code extensions (in the attached config): clangd, CMake T ([toolchain.md](toolchain.md)). Left: add a shader-language extension to the attached config (choose the extension ID).
- `[~]` **T-7** Several agents -- worktree (L-4), each in its own tmux windo ([toolchain.md](toolchain.md)). Left: one recorded run of two agents in parallel worktrees and tmux windows. After: L-4.
- `[~]` **T-8** Two images in layers ([toolchain.md](toolchain.md)). Left: full rebuild under Podman and `task check` recorded. After: N-8.
- `[~]` **T-9** Rebuild without repeated downloads ([toolchain.md](toolchain.md)). Left: command to reset buildah cache mounts (to verify); rebuild timing under Podman. After: N-8.
- `[ ]` **V-3** The main work scenario ([vscode.md](vscode.md)). Left: README Scenarios: VS Code inside the container as the first row; orchestration from the host as the second. After: D-7.
<!-- /index -->

Each file is self-contained within its subsystem. A new requirement goes into the file of its subsystem; if there is no such subsystem - a new file (its `# ` heading = the subsystem name). The table above is generated (`tools/req-status.py --write-index`, N-7), never edited by hand.
