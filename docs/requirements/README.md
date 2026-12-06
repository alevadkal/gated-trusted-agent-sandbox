# Development environment requirements (dev container for VS Code)

Status: **v0.6.2-draft**, 2026-11-29. The document is self-contained: the implementer has no access to
the discussion in which it originated. The mark **[to verify]** = a technical assumption
that must be confirmed by an experiment during implementation; if it is not confirmed -
go back to the requirement rather than silently working around it.

**Requirement implementation status (preliminary, based on the code review of 2026-11-29; `[x]` is set only after verification against code/artifacts):**
`[x]` implemented and verified against code; `[~]` partial/a stub exists/not fully verified;
`[ ]` not implemented or not verified; `[!]` contradiction/blocker. When a requirement changes, the check mark is removed until it is verified again.

## 0. Goal, threat model, principles

Diagrams of the components, boundaries and the delegation cycle: [../architecture.md](../architecture.md) (a summary; these requirements are the source of truth).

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
- **Confidentiality**: the internet is open, so the game code and the agents' tokens (in the home volume `agnt-snbx-NAME-home`) can technically be sent out by the agent via ordinary HTTPS. "Push is impossible" (S-13) only means "no credentials for our repos".
- **VS Code after autonomous work**: any connection of VS Code to the container after autonomous agent work = trust in everything the agent wrote to `/home/dev` and `/work` (settings, extensions, tasks, debug configs, Claude/OpenCode configs/plugins).
- **Sound** (`display` profile): a separate pipewire-pulse instance (`audio.md`) is an unrestricted client of the host PipeWire; without `client.access = "restricted"` it can be used to kill/move other streams, change the default device, the card profile (DoS, not code execution). With `restricted` (A-1) this is closed by WirePlumber **[to verify A-3]**. Module loading and microphone recording are closed.
- **Parsers on the host**: Weston and pipewire-pulse run as the host user and parse input from the container; their vulnerabilities are a residual risk.
- **A host user in the `docker` group has root on the host** (documented Docker behavior, common on developer machines): any process running as the user, including the host agent, can get root via `docker run -v /:/host`; `deny` on `sudo` does not help. The sandbox does not need the group (rootless Podman). Measures: the H-5 hook asks the human on any docker/podman command; build and run foreign code only via `sandbox-task`, not on the host.
- **Recovery**: "rebuild the container" does not cure volumes (`/work`, `/home/dev` without `nosuid`, survive a rebuild together with implants in `~/.bashrc`, `~/.claude/`, `~/.config/opencode`/OpenCode XDG data **[to verify]**, `.git/hooks`, setuid files). Full recovery = `sandbox.sh reset --all`.
- **Host DoS**: `dev` can fill the shared tmpfs `/run/user/1000` via the gate directory; S-4 limits CPU/RAM/pids.

**Two modes (user's decision 2026-12-06, after the architecture review below).** The engine serves
any agent (Claude Code, OpenCode, others: "quacks, flies and swims, each moderately"), so the
boundary is the container, not a feature of one agent. One sandbox = one agent (Claude and
OpenCode in different sandboxes, D-10).
- **Normal mode** - a task on our own code ("do this", often only "read and tell me"); the goal is
  that nothing inside needs a confirmation. The agent is not an adversary; the risks are its
  mistakes and an occasional injection from what it reads. Needed and enough: a copy in, the
  result back as a branch or files (no host mounts, already so); no host secrets in the sandbox;
  no access to the host and the LAN (netguard), the internet open; a review of returned code
  before it runs on the host. Root inside a rootless container gives nothing on the host, so in
  this mode `sudo` inside is free: **no gate**.
- **Strict mode** - foreign code or untrusted sources (`sandbox-task`, a foreign repo, untrusted
  mode): everything as above plus the gate, the integrity checks (N-4) and the extra pull checks.
- **The internet** (user 2026-12-06: "the paranoia is understood, but only partly"): it cannot be
  switched off - the agent reaches its model over it. Its two risks are code leaving (nothing to
  lose: this repo is public; a closed project should get a strict sandbox) and an injection from a
  page that makes the agent return harmful code (stopped by the review, not by the network). An
  allowlist (model API and package registries only, via a proxy) stays an option for strict mode.
- **System development** (this repo: its code later runs on the host as the user - hooks, gate,
  `install.sh`): the review before `./install.sh` is the real barrier; `fetch` must flag branches
  that touch `host/`, `install.sh`, `container/sudo` (finding 1 below). Ordinary development (a
  game, libraries) needs nothing beyond normal mode; building and running inside the container
  (profile `display`) avoids running agent code on the host at all.

**Architecture review 2026-12-06** (Claude Opus, read-only, asked to be blunt; findings and what we
decided, with the reason; "proposed" = not decided by the user yet):

| # | Finding | Decision and why |
|---|---|---|
| 1 | Critical: sandbox agents can edit the host's security code (`host/task/task-hook`, gate daemon, `install.sh`); `install.sh` copies the working tree (dirty, any branch), `--link` makes a checked-out agent branch live at once | Done 2026-12-06: in the engine repo `fetch` lists each changed file that runs on the host or decides what the host agent may do as `HOST CODE` (`check-text.py --engine`: `host/`, `install.sh`, `sandbox.sh`, `tools/`, `.githooks/`, `container/sudo`, `container/netguard`, Dockerfiles, compose files, `.claude/`) and ends with a warning (`tests/test-fetch.py`). Proposed: `install.sh` refuses a dirty tree (or asks); `--link` stays for debugging with a warning. Why: for system development the review before install is the only barrier, so it must be pointed at the dangerous files. |
| 2 | High: the gate (about 835 lines + 930 test lines) guards root inside a rootless container, a low-value asset; N-4 runs inside the box it checks; the denylist misses `sed`, `tar --to-command`, rpm scriptlets, `chmod u+s` | Decided (user 2026-12-06): two modes above, no gate in normal mode; the gate stays for strict mode. The denylist gaps are known (S9); an allowlist only if the gate is ever extended. |
| 3 | High: the task container is shared, persistent and online; `sandbox-task put` is auto-allowed for any file outside a 22-pattern denylist (`credentials.json`, `*.tfstate`, `kubeconfig` pass); a planted `~/.bashrc` can fake `run` output for another project | Proposed: `put` always asks (copying into an online box is egress, not an edit); a fresh task container per task or `task reset` between projects. |
| 4 | High: host git/rsync talk live to container `git upload-pack` / `rsync --server` that the agent can replace; `fetch` has no `fsckObjects` | Done 2026-12-06: `fetch` runs with `transfer.fsckObjects` (a malformed object refuses the fetch; `tests/test-fetch.py`). Proposed: later a "dead" transfer (`git bundle`, tar with a safe extract) instead of live protocols, which also drops rsync. Why not more urgent: the host parses the data either way; the known rsync server-side CVEs are fixed by the rsync >= 3.4 requirement; submodules are not fetched. |
| 5 | High: noVNC on host loopback is an origin the agent controls (it owns the netns, can replace websockify); `x11vnc -nopw` | Open (S10, live check). Option: drop noVNC (screenshots via `agnt-snbx-capture`, windows via the `display` profile). |
| 6 | Medium-high: the gate exchange lives in `/run/user/1000` (a full tmpfs breaks the whole desktop; logout wipes it, hence the stale-bind logic) | Open. With no gate in normal mode most sandboxes stop using it; strict mode: a size-capped directory or a socket. |
| 7 | Medium: netguard is a denylist from a snapshot (`HOST_IPS` at `up`, S11) | Accepted for now (a new host address is reachable until the next `up`); see "the internet" above. |
| 8 | Medium: host hooks are text matching; README overclaims ("edits outside the project always ask" - `sed -i` via Bash is not seen; `curl --unix-socket` to the podman socket is not caught) | Proposed: README calls them speed bumps against accidents, not a boundary; the real fix is the host agent under a separate user (open.md). |
| 9 | Medium: `/dev/dri/renderD128` and `PERFMON` in the base compose, so also in `headless` | Kept (checked 2026-12-06): both are there on purpose - OB-1, the agent's own headless Weston renders on the GPU in every profile (how the agent sees the game, `agnt-snbx-capture`); T-10, `PERFMON` is the user's decision 2026-12-05 (profiling). The reviewer missed these rows. Revisit only if OB-1 moves to software rendering. |
| 10 | High (process): infrastructure instead of the product; 145 IDs, `req-status` with priorities, graph, coverage; a long history of reviews | Partly agreed (user 2026-12-06): `history.md` keeps only decisions (routine progress is in git log), long narrative leaves the rows. Not agreed: the graph stays - it shows progress at a glance (the reviewer judged by tool size, not by use). The repo is the engine; the game is a separate project (the reviewer read "ourgame" as the game). |
| 11 | Medium: `[x]` is not "verified": 104 rows have no test or reason (N-11); no adversarial run | Known debt (N-11). A red team only in a throwaway VM (open.md). |
| 12 | Medium: security properties are checked from inside the attacked box | Proposed: an outside-in check on `up` (netguard rules read from outside, probes from a fresh container in the netns, `podman inspect` of mounts). |
| 13 | Medium: accepted code is built on the host at all | For ordinary projects: build and run in the container (`display`); a recommendation, not a rule. |
| 14 | Medium: fragile on logout/reboot/upgrade (transient units die at logout, `install.sh` stops all gates, manual uninstall, many rules to remember) | Open. Fewer gates (normal mode) removes most of it; Quadlet/template units later. |
| 15 | Low-medium: too many layers (bash CLI, compose via the podman socket, own conf parser, python daemons) | Open; no rewrite now. |

**Host change principle:** nothing is installed into the host system by the environment (user's decision 2026-12-05, H-1; until then RPM `agnt-snbx-host`). The host side runs from `~/.agnt-snbx` (a copy of `host/` made by `./install.sh`, or a link while debugging) as transient `systemd --user` units; dependencies are ordinary distro packages. Outside the repo the host has only: `~/.agnt-snbx` (H-1), the sandbox directories the user creates (M-4) and their registry `~/.config/agnt-snbx/sandboxes/NAME` (M-6), the optional `~/.config/agnt-snbx/task.conf`, `~/.config/agnt-snbx-vscode/sandboxes/NAME` (S-11), the `~/.local/bin/agnt-snbx`, `~/.local/bin/sandbox-task` and `~/.claude/skills/sandbox-task` links and two hooks in `~/.claude/settings.json` (H-3, all put and removed by `install.sh`), runtime directories in `$XDG_RUNTIME_DIR` (disappear by themselves), Podman images/volumes/networks `agnt-snbx*` (rootless, in the user's containers storage).

## Host facts (2026-11-28)
- openSUSE Tumbleweed, XFCE on **X11**, AppArmor (no SELinux). 32 CPU, 125 GB RAM.
- GPU **AMD RX 7900** (Mesa/RADV): `/dev/dri/card1`, `/dev/dri/renderD128`. GIDs on the host: `video=485`, `render=488`.
- Container engine: **rootless Podman 6.1** (since 2026-12-03, keep-id user namespace: `dev` uid 1000 = the host user, container root = the first subordinate uid; to verify live), compose provider docker-compose, cgroup v2; openSUSE delegates only `pids` to users (memory/CPU limits are not ours, S-4). Before the switch: Docker 29 rootful. firewalld is active.
- Network services listen on the host (sshd and others) - on all addresses and on `127.0.0.1`. Why it matters: anything listening not only on loopback would be reachable by the container via the container network gateway or the host's LAN address; this is what netguard closes (S-6). How to find them on your host: `ss -tln`; `sandbox.sh check` itself takes the ports listening not on loopback and verifies that they are closed from the container (N-3).
- Host DNS is the router (by default `DNS_SERVER=192.168.0.1` in `agnt-snbx.conf`; change it for your network).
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
| [agents.md](agents.md) | Agents: hints, managed settings, commit author, orchestration from the host, OpenCode | D-5..D-7 | `[~]` D-8, D-9, D-10, O-1, O-2, O-3, O-4, O-6; `[ ]` D-11, O-5, O-7, O-8 |
| [audio.md](audio.md) | Audio | A-1..A-2 | `[~]` A-3; `[ ]` A-4 |
| [boundary.md](boundary.md) | Container boundary and credentials | S-2..S-4, S-11 | `[~]` S-1, S-5, S-12, S-13 |
| [checks.md](checks.md) | Non-functional requirements and checks | N-1, N-4..N-7, N-9 | `[~]` N-2, N-3, N-8, N-11; `[ ]` N-10 |
| [display.md](display.md) | Run profiles, display, input | P-1, P-4 | `[~]` P-2, P-5, P-6; `[ ]` P-3 |
| [exchange.md](exchange.md) | Code exchange with the host | X-1..X-5, X-7..X-8, X-10, X-12..X-13 | `[~]` X-6, X-9, X-11, X-14, X-15 |
| [host-package.md](host-package.md) | Host components | H-1..H-6 |  |
| [layout.md](layout.md) | Composition and layout | L-1..L-3, L-6 | `[~]` L-4, L-5 |
| [network.md](network.md) | Network: internet open, host and LAN closed | S-7..S-9 | `[~]` S-6, S-10 |
| [sandboxes.md](sandboxes.md) | Several sandboxes: engine, environments, named sandboxes | M-2..M-3, M-5, M-13, M-15..M-16, M-20 | `[~]` M-4, M-6, M-7, M-12, M-14, M-18, M-19; `[ ]` M-1, M-8, M-9, M-10, M-11, M-17, M-21, M-22 |
| [sudo-gate.md](sudo-gate.md) | User and sudo gate | D-2..D-4, G-3, G-9..G-17, G-19 | `[~]` D-1, G-1, G-2, G-4, G-5, G-6, G-7, G-8; `[ ]` G-18 |
| [toolchain.md](toolchain.md) | Toolchain | T-1..T-5, T-8, T-10 | `[~]` T-6, T-7, T-9 |
| [vscode.md](vscode.md) | VS Code | V-1..V-2 | `[ ]` V-3 |
| [history.md](history.md) | Decision history |  |  |
| [open.md](open.md) | Open questions, deferred, ideas |  |  |

**Priorities** (user 2026-12-06; `Priority:` in the row, inherited through `After:`; work order:
`tools/req-status.py`): 1 very high - to run a single agent in a sandbox; 2 high - needs the host.

- 1 very high: none
- 2 high: D-9, G-2, G-6, G-8, L-5, M-12, M-14, M-18, N-2, N-8, A-3, G-4, N-3, O-1, O-4 (via After), D-10, P-6, S-1, S-6, S-10, T-9, X-11, X-14, X-15, X-9

**Open requirements** (ID, what it is, what is left; dependency order and graph:
`tools/req-status.py`; local Graphviz graph: `tools/req-status.py --dot`):

- `[~]` **OB-4** Frame-by-frame debugging without code changes ([agent-observability.md](agent-observability.md)). Left: renderdoc frame capture unsolved (no Vulkan-on-Wayland, no keyboard-less trigger); decide X11/Xvfb path or accept apitrace.
- `[~]` **OB-10** Input for the agent ([agent-observability.md](agent-observability.md)). Left: record/replay in the game itself belongs to the game repo; environment side done.
- `[~]` **D-8** The sandbox as the host agent's workplace ([agents.md](agents.md)). Left: inner-agent half and end-to-end host -> sandbox -> result cycle under Podman. After: D-7, X-11, X-6.
- `[~]` **D-9** A cheap path for an agent that only uses the sandbox tools ([agents.md](agents.md)). Left: repeat the fresh-session test with the renamed `sandbox-task` skill. Priority: 2.
- `[~]` **D-10** Third-party AI providers -- legal risks for the user ([agents.md](agents.md)). Left: check the warning text is in the rebuilt image and loaded into the sessions. After: O-4. Priority: 2.
- `[ ]` **D-11** More harnesses ([agents.md](agents.md)). Left: which harnesses (the user's choice), their adapters. After: M-11.
- `[~]` **O-1** OpenCode is installed into the image ([agents.md](agents.md)). Left: the row's `[to verify]` (version freshness, binary path, no optional runtime deps / size) and a real non-cached `podman build` of the pin; version = pin verified by the N-8 run. After: N-8. Priority: 2.
- `[~]` **O-2** OpenCode config in the image, root-owned ([agents.md](agents.md)). Left: test that a project `opencode.json` in `/work` cannot weaken the system policies (`opencode debug config`). After: O-1.
- `[~]` **O-3** Prohibition of push/publish/external side effects ([agents.md](agents.md)). Left: a real OpenCode session trying `git push` is blocked; record bypasses covered by S-13 and the network. After: O-2, S-13.
- `[~]` **O-4** Instructions for the OpenCode agent ([agents.md](agents.md)). Left: prove in a real OpenCode session that AGENTS.md reaches the prompt. After: O-1. Priority: 2.
- `[ ]` **O-5** OpenCode does not weaken the sudo gate ([agents.md](agents.md)). Left: OpenCode `sudo` goes through the gate; `check` scans OpenCode config/XDG dirs for sockets, tokens, bypass instructions. After: O-2, S-13.
- `[~]` **O-6** Checking OpenCode in N-3/N-4 ([agents.md](agents.md)). Left: compare the version with the pin, deny/policy files with the image reference, scan XDG dirs for credentials. After: O-1, O-2.
- `[ ]` **O-7** OpenCode documentation ([agents.md](agents.md)). Left: README section: running OpenCode, config/logs, updating the pin, differences from Claude Code. After: O-1, O-2, O-3.
- `[ ]` **O-8** OpenCode writes its own requirements ([agents.md](agents.md)). Left: the run and the decision on the draft. After: M-12, D-10.
- `[~]` **A-3** N-3 checks (profile display): pactl load-module module-null- ([audio.md](audio.md)). Left: live `check` in `display` under Podman; confirm `pactl kill-client` and `paplay` cases are covered. After: N-8. Priority: 2.
- `[ ]` **A-4** Fallback options ([audio.md](audio.md)). Left: fallback only if A-3 fails; close as not needed once A-3 passes. After: A-3.
- `[~]` **S-1** Agents run only in the container. The main way: sandbox.sh s ([boundary.md](boundary.md)). Left: live: `shell`/`task shell` run as `dev` under Podman, recorded. Priority: 2.
- `[~]` **S-5** Ports are published on the netguard service, only on host 12 ([boundary.md](boundary.md)). Left: review 2026-12-06 (M-22): dev serves the noVNC page itself: a replaced page in the user's browser can reach other sandboxes and host loopback (S10, to check live).
- `[~]` **S-12** check-sandbox.sh as dev checks (including with VS Code attac ([boundary.md](boundary.md)). Left: add `ssh-add -l`, `gpg -K`, `~/.docker/config.json` to `check-sandbox.sh` (open.md Checks); live with VS Code attached.
- `[~]` **S-13** The container has no tokens for git hostings and registries ([boundary.md](boundary.md)). Left: add a token scan to `check` (`~/.git-credentials`, `gh/hosts.yml`, `.npmrc`, `.pypirc`, `GH_TOKEN`/`GITHUB_TOKEN`...).
- `[~]` **N-2** sandbox.sh: up [headless|display], down, stop-host, shell [- ([checks.md](checks.md)). Left: live `shell`, `root`, `code`, `reset` (interactive); the others verified by the N-8 run. Priority: 2.
- `[~]` **N-3** check-sandbox.sh as dev, without sudo: no engine socket (doc ([checks.md](checks.md)). Left: the `display` profile clauses (no host X11, sound) in a `--display` run; keep a log of the console run (`gate-console.sh`); the headless clauses verified by the N-8 run. After: N-8, M-20. Priority: 2.
- `[~]` **N-8** Live verification pass after the Podman switch ([checks.md](checks.md)). Left: a non-cached rebuild run and a `--display` run (N-3, A-3); save the full run output in the log dir; the cached headless pass done (36/36). Priority: 2.
- `[ ]` **N-10** Python linters ([checks.md](checks.md)). Left: the choice of linters and their config, the lint command and the pre-commit hook. After: D-7.
- `[~]` **N-11** Requirement coverage by tests ([checks.md](checks.md)). Left: technical debt (user 2026-12-06): tag the other tests and give the remaining rows `.
- `[~]` **P-2** [to verify]: Vulkan (RADV) and GL (EGL) in the container ren ([display.md](display.md)). Left: experiment: Vulkan/GL frames via Weston linux-dmabuf without CPU copies, frame rate/vsync vs native.
- `[ ]` **P-3** X-only clients (if needed): rootful Xwayland inside the cont ([display.md](display.md)). Left: deferred (open.md): Xwayland inside the container if needed.
- `[~]` **P-5** Input ([display.md](display.md)). Left: gamepads deferred (open.md: `devices:` mechanism); keyboard and mouse verified 2026-11-30.
- `[~]` **P-6** Task container `agnt-snbx-task` ([display.md](display.md)). Left: fix the row: `TASK_MEM_LIMIT`/`TASK_CPUS` do not exist (only `TASK_PIDS_LIMIT`; memory/CPU are not ours, S-4); live `task down|shell|reset`, `put-files/pull-files --task`, task pids limit; `task up|check` verified by the N-8 run. Priority: 2.
- `[~]` **X-6** rsync ([exchange.md](exchange.md)). Left: test the path charset check and `go-w`; a version check for rsync >= 3.4; `--task` variant (symlink/setuid stripping verified by the N-8 run). **Fixed 2026-12-06 (M-22: S1, high):** `pull-files [--task] [--all] <path>` uses the `sandbox-task pull` rules: the list `host/task/pull-exclude` (one file for both; X-14) is passed as `--exclude` and a `<path>` with an excluded component is refused (`--all` copies anyway), files arrive without the exec bit (`Fa-x`). Live 2026-12-06 in `ourgame`: a directory with `.git/config`, `CLAUDE.md`, `sub/.claude/`, an executable `run.sh` came back as `data.txt` and `run.sh` (`-rw-r--r--`) only; `pull-files inbox/x/.git` refused. Cold review of the fix (2026-12-06) found a bypass: a directory laid out as a bare repository (`HEAD`, `config`, `objects/`, `refs/`) under any other name is a git repository for git, which reads its `config` -> `HEAD` is excluded too (git needs it to see a repository); also `.gemini` and other agent config directories, `mise.toml`; a trailing `/` in `<path>` is dropped (it copied the contents straight into `sandbox-out/`); `--task` refuses a symlinked `sandbox-out` like `sandbox-task pull`. Live 2026-12-06: a pulled `fake/` with `HEAD`, `config`, `objects/`, `refs/` arrived without `HEAD`, `git rev-parse` there: not a git repository; `.gemini/` not copied. Also left: an offline test of the refusal (the stub podman has no running container); residual risk: other tools that run code from files in a directory (e.g. a `Makefile` someone runs) - pulled files are untrusted data, review before running anything there.
- `[~]` **X-9** sandbox.sh init: git init /work/main as dev + push. sandbox ([exchange.md](exchange.md)). Left: live `init` -> `reset` (fetch first, volume recreated) -> `reset --all`. Priority: 2.
- `[~]` **X-11** `sandbox.sh put-files [--task] [--force] <host directory> [n ([exchange.md](exchange.md)). Left: the `--task` variant live; the dev variant verified by the N-8 run. Priority: 2.
- `[~]` **X-14** Attack analysis of `sandbox-task` and the X-13 hook ([exchange.md](exchange.md)). Left: the installed copy reads it after `./install.sh`. Priority: 2.
- `[~]` **X-15** Live test of D-9 (2026-12-02) ([exchange.md](exchange.md)). Left: confirm `sandbox-task help`/skill text after Podman; decide on `--allow-root` for system packages (open.md). Priority: 2.
- `[~]` **L-4** Layout of /work (owner dev): /work/main -- the main git repo ([layout.md](layout.md)). Left: a check that is not vacuous (`/work/trees` is created by `init` right before the test looks), owner `dev` on `/work`, `/work/main` after `init`.
- `[~]` **L-5** Lifecycle -- only `sandbox.sh` ([layout.md](layout.md)). Left: a real logout/reboot (stale gate dir -> `--force-recreate dev`), stopped task container, netguard crashed while dev stays (stopped dev and stop-host + up verified by the N-8 run). Priority: 2.
- `[~]` **S-6** iptables in the netguard netns, only the filter table (the n ([network.md](network.md)). Left: the row's `[to verify]` on the iptables backend next to netavark; probes of 100.64/10, 169.254/16, 224/4, 240/4; behaviour of the probed ranges verified by the N-8 run. Priority: 2.
- `[~]` **S-10** "Host ip:port" exceptions -- a list in the netguard config, ([network.md](network.md)). Left: one live test: `ALLOW_HOST` opens only the given ip:port. After: S-6. Priority: 2.
- `[ ]` **M-1** Terms ([sandboxes.md](sandboxes.md)). Left: terms used consistently in code and docs once the M-17 rewrites are done. After: M-17, M-21.
- `[~]` **M-4** Sandbox directory, created by a script ([sandboxes.md](sandboxes.md)). Left: `RECIPE`/`--recipe` (M-21, M-8..M-10). (`GATE_UI` removed 2026-12-06, G-17: refused with a hint.) **Fixed 2026-12-06 (M-22: S2/C1, C4, S8/C7):** `agnt-snbx.conf` is data: one parser `read_conf` for `need_name`, `list`, `check` and `compose.vars` (empty lines, `# comments`, `KEY=value` with known keys only, each once; per-key value check: `NAME` rule, `PROFILE`/`GATE_UI` from a list, `REPO` absolute path of `[A-Za-z0-9_./+@-]` (no spaces), IPv4, `ip:port` list, numbers, port 1024..65535; a bad line stops with its line number, the value is not printed); `compose.vars` is written from the parsed keys, quoted; `set_conf` (`new`, `up display`) checks the value first and writes without sed; `up` checks profile and port before writing anything; the task container's `task.conf` uses the same parser (`DNS_SERVER`, `TASK_PIDS_LIMIT`). Offline: `tests/test-sandbox-dir.py` (`$(...)`, backquotes, quoted port, duplicate key, `R&D` repo, `up '$(cmd)'`: refused, nothing run or written). **Review 2026-12-06 (M-22), left:** failed `new` leftovers, no warning about leftover volumes (C10); stale key list (C12). After: M-21, M-10.
- `[~]` **M-6** Registry ([sandboxes.md](sandboxes.md)). Left: review 2026-12-06 (M-22): `rm` drops the entry even when removal failed (C3); refusals without what-to-do, silent EOF at the re-point prompt (C8).
- `[~]` **M-7** git-style CLI ([sandboxes.md](sandboxes.md)). Left: the environment/recipe column of `list` (M-21). `gate watch --all` done 2026-12-06 (G-16: no sandbox directory needed). **Fixed 2026-12-06 (M-22: C9, S2):** `agnt-snbx -C DIR SUBCOMMAND` (git order) works too (`-C` twice refused; the H-5 ask rules by prefix cover only the order after the subcommand); walk-up trusts only registered directories (M-6). After: M-4.
- `[ ]` **M-8** Image contract ([sandboxes.md](sandboxes.md)). Left: the contract written as the engine's own document (from the audit) and `check` verifying it.
- `[ ]` **M-9** Distro-specific code only in environment recipes ([sandboxes.md](sandboxes.md)). Left: move distro-specific code into `environments/` and per-base adapters; offline grep test. After: M-8, M-10.
- `[ ]` **M-10** Where environments live and how images are built ([sandboxes.md](sandboxes.md)). Left: `environments/tumbleweed`, engine-appended final stage (gate parts, hints, harden), image tags, task image on the same final stage. After: M-8, M-21.
- `[ ]` **M-11** Agent harnesses are pluggable ([sandboxes.md](sandboxes.md)). Left: harness adapter boundary; harness checks from the adapter. After: M-8.
- `[~]` **M-12** Several sandboxes up at the same time, independent of each o ([sandboxes.md](sandboxes.md)). Left: live: two sandboxes in `display` at once (two windows, two pulse instances with their D-Bus names, `down` of one keeps the other) - `podman-live.sh --display` while a working sandbox is in `display`, at the desk. Priority: 2.
- `[~]` **M-14** Isolation between sandboxes ([sandboxes.md](sandboxes.md)). Left: review 2026-12-06 (M-22): quoted `VNC_WEB_PORT` makes the probe vacuous (C4); the live test does not assert the address probe or a positive control (C5); noVNC page served by dev can reach other sandboxes through the user's browser (S10, to check live). Priority: 2.
- `[ ]` **M-17** Rows of other files to rewrite ([sandboxes.md](sandboxes.md)). Left: the other listed rows, as each step lands. After: M-2, M-10, M-11.
- `[~]` **M-18** Host agent hooks ([sandboxes.md](sandboxes.md)). Left: the user's `ask` rule `Bash(agnt-snbx root:*)` in `~/.claude/settings.json` (a second layer; not edited by agents). Priority: 2.
- `[~]` **M-19** Tests ([sandboxes.md](sandboxes.md)). Left: M-2 and M-11 offline tests; tests per built-in recipe (M-21). **Review 2026-12-06 (M-22):** test weak spots C11. After: M-2, M-7, M-11, M-12, M-14.
- `[ ]` **M-21** Terms and structure cleanup ([sandboxes.md](sandboxes.md)). Left: rename in requirements and code; split `sandbox.sh` when step 4 lands.
- `[ ]` **M-22** Findings of the reviews 2026-12-06 ([sandboxes.md](sandboxes.md)). Left: C3 (entry kept on failure), C10, S9, C8, C5/C11, C12, S10, S11; live checks.
- `[~]` **D-1** A single user dev (uid/gid 1000) for agents and VS Code. sud ([sudo-gate.md](sudo-gate.md)). Left: add checks for NOSETENV/empty env_keep (`sudo -l`) and a locked root password; setuid part already in `check`.
- `[~]` **G-1** The control point is a sudo approval plugin ([sudo-gate.md](sudo-gate.md)). Left: checks: caller's PYTHONPATH/PYTHONHOME ignored, `sudoedit` denied, `sudo -l`/`-v` do not reach the plugin; drop the pam_exec fallback text.
- `[~]` **G-2** Data for the decision: argv, basename(argv[0]) (exactly sudo ([sudo-gate.md](sudo-gate.md)). Left: a live look at a real chain in the console (`gate show`); `_chain` and sudoedit denial verified offline by `tests/test-gate-plugin-rules.py`. After: M-20. Priority: 2.
- `[~]` **G-4** The gate plugin (lists, limits, timeouts - constants at the ([sudo-gate.md](sudo-gate.md)). Left: live N-4 run on the rebuilt image showing plugin/sudoers/sudo.conf/managed settings unmodified; decide on the PAM config hash. After: N-8. Priority: 2.
- `[~]` **G-5** Request ([sudo-gate.md](sudo-gate.md)). Left: offline test of request writing (O_EXCL/O_NOFOLLOW, rename, 128-bit nonce, printable reason from user_env).
- `[~]` **G-6** Waiting ([sudo-gate.md](sudo-gate.md)). Left: live sequence: allow, timeout (short `SUDO_GATE_TIMEOUT`), daemon-rejected request = immediate deny, hint on each deny. **Review 2026-12-06 (M-22):** `sudo tmux` and other root shells from the image are not on the denylist (S9). After: M-20. Priority: 2.
- `[~]` **G-7** Auto-deny is notified ([sudo-gate.md](sudo-gate.md)). Left: check of timeout and gate-error hints and the `.denied` format; test that HINTS match the requirement text. After: G-6.
- `[~]` **G-8** Directories ([sudo-gate.md](sudo-gate.md)). Left: orphaned gate directory after a real logout/relogin: detected by `check`, fixed by `up`; mounts verified by the N-8 run. Priority: 2.
- `[ ]` **G-18** Agent reviewers - architecture only, not implemented ([sudo-gate.md](sudo-gate.md)). Left: deferred (open.md): scanner/decider agents later; keep the hooks (`show --json` untrusted, `by` field).
- `[~]` **T-6** VS Code extensions (in the attached config): clangd, CMake T ([toolchain.md](toolchain.md)). Left: add a shader-language extension to the attached config (choose the extension ID).
- `[~]` **T-7** Several agents -- worktree (L-4), each in its own tmux windo ([toolchain.md](toolchain.md)). Left: one recorded run of two agents in parallel worktrees and tmux windows. After: L-4.
- `[~]` **T-9** Rebuild without repeated downloads ([toolchain.md](toolchain.md)). Left: command to reset buildah cache mounts (to verify); rebuild timing under Podman. After: N-8. Priority: 2.
- `[ ]` **V-3** The main work scenario ([vscode.md](vscode.md)). Left: README Scenarios: VS Code inside the container as the first row; orchestration from the host as the second. After: D-7.
<!-- /index -->

Each file is self-contained within its subsystem. A new requirement goes into the file of its subsystem; if there is no such subsystem - a new file (its `# ` heading = the subsystem name). The table above is generated (`tools/req-status.py --write-index`, N-7), never edited by hand.
