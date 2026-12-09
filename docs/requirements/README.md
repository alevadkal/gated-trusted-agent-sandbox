# Development environment requirements (dev container for VS Code)

Status: a living document, the rows describe the current behaviour (last cleaned 2026-12-07, after G-0 and G-0d; history: [history.md](history.md)). The document is self-contained: the implementer has no access to
the discussion in which it originated. The mark **[to verify]** = a technical assumption
that must be confirmed by an experiment during implementation; if it is not confirmed -
go back to the requirement rather than silently working around it.

**Requirement implementation status** (`[x]` is set only after verification against the code by a test, a `check` or a recorded live run, N-11):
`[x]` implemented and verified; `[~]` partial/a stub exists/not fully verified;
`[ ]` not implemented or not verified (the row says `Left:`, N-7); `[!]` contradiction/blocker; `[-]` deferred or superseded: not worked on now, the row says `Deferred:` why instead of `Left:` (N-14). One deferral rule: a deferred row stays in its file as `[-]` with `Deferred:`. When a requirement changes, the check mark is removed until it is verified again.
**Splitting a row** (user 2026-12-06): both parts stay in the graph. The original row keeps its ID, is narrowed to the done part and gets `[x]`; the remainder becomes a new row with the next suffix (D-8c -> D-8d) and `After:` the original.

## 0. Goal, threat model, principles

Diagrams of the components, boundaries and the delegation cycle: [../architecture.md](../architecture.md) (a summary; these requirements are the source of truth).

Agents (Claude Code in `bypassPermissions`, OpenCode in the sandbox autonomous mode, and any others
they install for themselves) work inside the container almost without restrictions on C/C++/graphics/games.
Security restrictions are enforced by the boundaries of the container/network/display, by no sudo inside (G-0) and by root-owned
agent configs, not by trust in the agent's prompt.

What we protect, by priority:
1. **Host**: files, services, credentials, local network, desktop. The main thing.
2. **Source repository on the host**: the agent works with a copy, the original is not mounted.
3. **Outside world**: push/publish/PR is done only by the user, only from the host.

**We do not restrict** reading the internet (search, documentation, packages).

**Threat model, two levels of strictness:**
- **Default: agent error** (misunderstood task, `rm -rf` in the wrong place). Barriers of the "cannot be done by accident" kind are enough.
- **Exception: the container boundary, the network (`boundary.md`), the display (`display.md`) and the absence of sudo inside (G-0, `sudo-gate.md`)** must withstand **deliberate circumvention** by an *unapproved* process (prompt injection from the internet is possible).
- **What the user does on the host is trusted in full.** We are not a CTF: we do not build expensive integrity-checking mechanisms (only the `check` comparison N-4).
- Container escape via a kernel vulnerability is not part of the model.
- **How we verify** (user's decision 2026-12-02): we design the boundary against deliberate circumvention and verify it by **code review**, including by a cold reviewer in the attacker role (only reading code and checks in a temporary directory, it does not touch containers). **We do not perform live escape attempts (red team)**: holes are found in the course of review and work. Review findings are recorded in the requirements: what was found and fixed, verified attacks that do not succeed, and known residual issues, deferred (example - X-14).

**Known issues, deferred** (not fixed and not judged harmless; weigh them for your own use):
- **VS Code is a trusted channel.** VS Code connected to the container (its server runs as `dev`, next to the agents) can open a terminal on the host, open a URL in the host browser, etc.; extensions execute what the agent writes (git config, `.vscode/`, debugging). Rule: **while agents work autonomously, the VS Code window to the container is closed.** We connect when we are sitting at the keyboard.
- **Injection via third-party content and reports from the sandbox** (discussion 2026-12-02): the text of a third-party repo read on the host, and any report from the sandbox, can carry a prompt injection into an agent with rights on the host; natural-language text cannot be fully sanitized. Measures: by default third-party code is **executed** only in the sandbox (`sandbox-task`); **untrusted mode is enabled by the user** - then reading (clone, unpacking) also happens in the sandbox, and a short report is returned to the host; the agent checks the report for manipulation (instructions to it, requests to run something on the host, change settings, urgency) and reports it to the user; the host agent's rights are limited (H-4, X-13, `deny`); important decisions based on the report are made by a human.
- **Confidentiality**: the internet is open, so the game code and the agents' tokens (OpenCode in the home volume `agnt-snbx-NAME-home`; Claude in the shared store `~/.local/share/agnt-snbx/claude-auth/store/`, one login for every `AGENT=claude` sandbox and the task container, D-13b) can technically be sent out by the agent via ordinary HTTPS. "Push is impossible" (S-13) only means "no credentials for our repos".
- **VS Code after autonomous work**: any connection of VS Code to the container after autonomous agent work = trust in everything the agent wrote to `/home/dev` and `/work` (settings, extensions, tasks, debug configs, Claude/OpenCode configs/plugins).
- **Sound** (`display` profile): a separate pipewire-pulse instance (`audio.md`) is an unrestricted client of the host PipeWire; without `client.access = "restricted"` it can be used to kill/move other streams, change the default device, the card profile (DoS, not code execution). With `restricted` (A-1) this is closed by WirePlumber **[to verify A-3]**. Module loading and microphone recording are closed.
- **Parsers on the host**: Weston and pipewire-pulse run as the host user and parse input from the container; their vulnerabilities are a known issue, deferred.
- **A host user in the `docker` group has root on the host** (documented Docker behavior, common on developer machines): any process running as the user, including the host agent, can get root via `docker run -v /:/host`; `deny` on `sudo` does not help. The sandbox does not need the group (rootless Podman). Measures: the H-5 hook asks the human on any docker/podman command; build and run foreign code only via `sandbox-task`, not on the host.
- **Recovery**: "rebuild the container" does not cure volumes (`/work`, `/home/dev` without `nosuid`, survive a rebuild together with implants in `~/.bashrc`, `~/.claude/`, `~/.config/opencode`/OpenCode XDG data **[to verify]**, `.git/hooks`, setuid files). Full recovery = `sandbox.sh reset --all`, plus removing the shared Claude login store `~/.local/share/agnt-snbx/claude-auth/` (D-13b; `reset --all` and `rm` do not touch it; everyone logs in again).
- **Shared Claude login store** (D-13b, D-13): every container that mounts it (each `AGENT=claude` sandbox and the task container, where foreign code runs) can log all of them out, take the token, plant a token of another account (the others then silently work under it) or plant text that other agents read by `grep -r`; the watcher D-13c is a tripwire, not a barrier.
- **Sandbox volumes are readable by the host user** (S-15, found 2026-12-06): with keep-id `dev` is the host user, so what an agent writes in `/work` and `/home/dev` lies readable under `~/.local/share/containers/storage/volumes/`; an accidental `grep -r ~` by the host agent reads agent-written text, no hook sees it; the same holds for the shared Claude login store `~/.local/share/agnt-snbx/claude-auth/` (writable from every container that mounts it, D-13b). Measures: the H-7 deny entries of `install.sh` (volumes and the store); the host agent does not search the volumes directory; answers and reports move to a root-owned dir (X-17); dropping keep-id is under research (S-15).
- **Host DoS**: S-4 limits CPU/RAM/pids; the shared login store (D-13b) is the one host directory every Claude container can write.

**No sudo, no modes (G-0, G-0d; user 2026-12-07).** No container runs anything as root on an agent's request: `sudo` only prints a hint (G-0a). Root work goes through the image recipe (G-0d): a package that is needed goes into the image (T-9 top layer) and `up` rebuilds; the sandbox agent says in its answer what it needs and why. All sandboxes are of one kind: no normal/strict modes, no gate. The emergency pause stays: `freeze`/`thaw` (G-13). Why: G-0, G-0d; the two modes of 2026-12-06 are history ([history.md](history.md)).

**Principles** (user 2026-12-06, after the architecture reviews below):
- **One sandbox = one agent** (Claude and OpenCode in different sandboxes, D-10); the boundary is the container, not a feature of one agent.
- **Channels, not the inside** (review 2 F6): the host meets a sandbox only
  through narrow channels - git (`init`/`push`/`fetch`), `agent run` answers, `put-files`/
  `pull-files`, the terminal of `shell`, the Weston and pulse sockets (`display`), the shared
  Claude login store (D-13b), and `podman exec` itself (`shell`, `code`, `check`; user 2026-12-06: not used
  in agent mode; VS Code attaches through it - with VS Code the security is the user's
  responsibility, S-11). The host's safety rests on keeping them few and fully controlled on the host
  side (fsck, reports to files, filters, review, the store watcher D-13c); what happens inside the container is not
  trusted, so a `check` run inside is informational (it runs in the box it checks), and
  no outside-in self-check is built.
- **The internet** (user 2026-12-06: "the paranoia is understood, but only partly"): it cannot be
  switched off - the agent reaches its model over it. Its two risks are code leaving (nothing to
  lose: this repo is public; for a closed project see "Confidentiality" above) and an injection from a
  page that makes the agent return harmful code (stopped by the review, not by the network). An
  allowlist (model API and package registries only, via a proxy) stays an option.
  **Changed 2026-12-08** by the least-privilege rule below: the allowlist becomes the goal and
  the default (S-17); the open internet is an explicit per-sandbox opt-in.
- **Least privilege** (user 2026-12-08: "the general security rule is to give the minimum of
  rights"): every sandbox, container, hook and agent gets the minimum it needs; the default is the
  narrower right, a wider one is an explicit choice per case, recorded where it is made. Examples:
  a sandbox is untrusted unless declared trusted (S-16); the network is an allowlist unless opened
  (S-17); the host agent reads sandbox text only through a reader unless the sandbox is trusted.
- **System development** (this repo: its code later runs on the host as the user - hooks, the store
  watcher, `install.sh`): the review before `./install.sh` is the real barrier; `fetch` flags branches
  that touch the host code (finding 1 below). Ordinary development (a
  game, libraries) needs nothing more; building and running inside the container
  (profile `display`) avoids running agent code on the host at all.

**Architecture review 2026-12-06** (Claude Opus, read-only, asked to be blunt; findings and what we
decided, with the reason; "proposed" = not decided by the user yet):

| # | Finding | Decision and why |
|---|---|---|
| 1 | Critical: sandbox agents can edit the host's security code (`host/task/task-hook`, gate daemon, `install.sh`); `install.sh` copies the working tree (dirty, any branch), `--link` makes a checked-out agent branch live at once | Done 2026-12-06: in the engine repo `fetch` lists each changed file that runs on the host or decides what the host agent may do as `HOST CODE` (`check-text.py --engine`: `host/`, `install.sh`, `sandbox.sh`, `tools/`, `.githooks/`, `container/sudo`, `container/netguard`, Dockerfiles, compose files, `.claude/`) and ends with a warning (`tests/test-fetch.py`). Done 2026-12-06 (review 2 F3): `install.sh` refuses a dirty tree and a detached HEAD; `--link` removed. Why: for system development the review before install is the only barrier, so it must be pointed at the dangerous files. |
| 2 | High: the gate (about 835 lines + 930 test lines) guards root inside a rootless container, a low-value asset; N-4 runs inside the box it checks; the denylist misses `sed`, `tar --to-command`, rpm scriptlets, `chmod u+s` | Decided (user 2026-12-06): two modes above, no gate in normal mode; the gate stays for strict mode. The denylist gaps are known (S9); an allowlist only if the gate is ever extended. **Superseded by G-0 (2026-12-07):** no gate at all. |
| 3 | High: the task container is shared, persistent and online; `sandbox-task put` is auto-allowed for any file outside a 22-pattern denylist (`credentials.json`, `*.tfstate`, `kubeconfig` pass); a planted `~/.bashrc` can fake `run` output for another project | Proposed: `put` always asks (copying into an online box is egress, not an edit); a fresh task container per task or `task reset` between projects. |
| 4 | High: host git/rsync talk live to container `git upload-pack` / `rsync --server` that the agent can replace; `fetch` has no `fsckObjects` | Done 2026-12-06: `fetch` runs with `transfer.fsckObjects` (a malformed object refuses the fetch; `tests/test-fetch.py`). Proposed: later a "dead" transfer (`git bundle`, tar with a safe extract) instead of live protocols, which also drops rsync. Why not more urgent: the host parses the data either way; the known rsync server-side CVEs are fixed by the rsync >= 3.4 requirement; submodules are not fetched. |
| 5 | High: noVNC on host loopback is an origin the agent controls (it owns the netns, can replace websockify); `x11vnc -nopw` | **Done 2026-12-06** (review 2 F1 confirmed it, user: noVNC not needed): noVNC, x11vnc, websockify and the published port removed (S-5, S-14). |
| 6 | Medium-high: the gate exchange lives in `/run/user/1000` (a full tmpfs breaks the whole desktop; logout wipes it, hence the stale-bind logic) | **Closed by G-0 (2026-12-07):** no gate directory. |
| 7 | Medium: netguard is a denylist from a snapshot (`HOST_IPS` at `up`, S11) | Known issue, deferred (a new host address is reachable until the next `up`); see "the internet" above. |
| 8 | Medium: host hooks are text matching; README overclaims ("edits outside the project always ask" - `sed -i` via Bash is not seen; `curl --unix-socket` to the podman socket is not caught) | Proposed: README calls them speed bumps against accidents, not a boundary; the real fix is the host agent under a separate user (open.md). |
| 9 | Medium: `/dev/dri/renderD128` and `PERFMON` in the base compose, so also in `headless` | Kept (checked 2026-12-06): both are there on purpose - OB-1, the agent's own headless Weston renders on the GPU in every profile (how the agent sees the game, `agnt-snbx-capture`); T-10, `PERFMON` is the user's decision 2026-12-05 (profiling). The reviewer missed these rows. Revisit only if OB-1 moves to software rendering. |
| 10 | High (process): infrastructure instead of the product; 145 IDs, `req-status` with priorities, graph, coverage; a long history of reviews | Partly agreed (user 2026-12-06): `history.md` keeps only decisions (routine progress is in git log), long narrative leaves the rows. Not agreed: the graph stays - it shows progress at a glance (the reviewer judged by tool size, not by use). The repo is the engine; the game is a separate project (the reviewer read "ourgame" as the game). |
| 11 | Medium: `[x]` is not "verified": 104 rows have no test or reason (N-11); no adversarial run | Known debt (N-11). A red team only in a throwaway VM (open.md). |
| 12 | Medium: security properties are checked from inside the attacked box | Proposed: an outside-in check on `up` (netguard rules read from outside, probes from a fresh container in the netns, `podman inspect` of mounts). |
| 13 | Medium: accepted code is built on the host at all | For ordinary projects: build and run in the container (`display`); a recommendation, not a rule. |
| 14 | Medium: fragile on logout/reboot/upgrade (transient units die at logout, `install.sh` stops all gates, manual uninstall, many rules to remember) | Open. The gate units are gone (G-0); left: the display units and the watcher unit (D-13c); Quadlet/template units later. |
| 15 | Low-medium: too many layers (bash CLI, compose via the podman socket, own conf parser, python daemons) | Open; no rewrite now. |

**Architecture review 2 (2026-12-06)** - run as a delegated task (D-7) by Claude in the sandbox
`engine`, cold (code and threat model only, none of our reasoning), question: "is the protection
enough for the stated use". Its answer was read by `sandbox-answer-reader`; verdict: no container
escape found, the gaps are side channels. "Proposed" = not decided by the user yet:

| # | Finding | Decision and why |
|---|---|---|
| F1 | High: the noVNC page is an origin the agent controls in the user's browser (= review 1 item 5) | **Done 2026-12-06**: noVNC removed (S-5, S-14). |
| F2 | High: the host hook auto-allows `sandbox-task run` (online) and `put` - an egress channel with no prompt if the host agent is misled | **Done 2026-12-06** (user): `run` in `auto` gets no hook decision, the auto-mode classifier judges it (as for `curl` on the host in stock Claude Code); in other modes it asks (X-13). Search results are the search provider's responsibility; reading pages is the risk; strict when the user says the source is untrusted. A task container without network by default: open (X-16). `put` always asks: still proposed (review 1 item 3). |
| F3 | High (engine development): `install.sh --link` makes a checked-out agent branch run on the host; `core.hooksPath .githooks` and `.claude/settings.json` of an agent branch run on commit / session start | **Done 2026-12-06** (user: fix): `--link` removed (refused with a hint; `check` WARNs on an old link install); `install.sh` refuses uncommitted changes and a detached HEAD (also review 1 item 1b); rule in AGENTS_BRIEF and README: agent branches only with `git diff`/`show`/`log`, merged after review, never checked out (`tests/test-install.py`). |
| F4 | Medium-high: strict differs from normal only by the gate; the "extra pull checks" did not exist; the gate does not narrow what reaches the host | **Decided 2026-12-06** (user): the gate stays in strict mode for integrity of the guardrails inside, a log of needs (one-off approve vs into the image) and a smaller kernel surface (kernel exploits not counted on); the non-existent pull checks removed from the text. **Superseded by G-0 (2026-12-07):** no gate, no modes. |
| F5 | Medium: agent text (commit subjects, paths, `run` output) reaches the host agent unfiltered; `sandbox-answer-reader` is only in the engine repo, `install.sh` does not install it | **Decided 2026-12-06** (user): a question of the review process - agent text is not read automatically, all changes are reviewed. Done (user's idea: take the fetch result under the hood and pass it to the review): `fetch` writes its whole report (branch names, commit subjects, findings - agent text) to `sandbox-out/fetch-*.txt` and prints only what the script counted (branches, new commits, findings, HOST CODE, engine) and the file name; `fetch --print` shows the report (for the user; the hook allows only plain `fetch`); `tests/test-fetch.py`; rule in AGENTS_BRIEF. |
| F6 | Medium: `check` runs inside the box; in normal mode root inside can fake "All checks passed" | **Decided 2026-12-06** (user): solved by a small, fully controlled attack surface - the host meets the sandbox only through the channels listed in "Channels, not the inside" above; `check` inside is informational; no outside-in check (also review 1 item 12). |
| F7 | Medium: host git/rsync parse agent-controlled streams; no rsync >= 3.4 check, no size cap | **Known issue, deferred 2026-12-06** (user): solved by timely package updates (openSUSE Tumbleweed packages are fresh; the host has rsync 3.5); security scanning of the engine: N-12, low priority. |
| F8 | Medium: the X-8 review list misses self-running files (`.npmrc`, `conftest.py`, `setup.py`, `build.rs`, `.cargo/config`, husky, `.code-workspace`, ...) | **Decided 2026-12-06** (user): covered by a full review of all changes; the X-8 list is a review aid, not a barrier. |
| F9 | Medium: docs claim more than the code (edit-scope-hook sees only Edit/Write, "LAN closed" is a denylist, check claims) | **Done 2026-12-06** (user: remove what is not implemented from the docs): README now says the edit hook sees only Edit/Write (a guard against accidents, not a boundary), which `agnt-snbx` commands the hook allows, and that the network block is a deny list of ranges plus the host's addresses at `up` (also review 1 item 8). |
| F10 | Low-medium: "LAN closed" misses some ranges (198.18/15, 0/8, 192.0.0/24, router public IP); addresses after `up` (= S-6c) | **Done 2026-12-06** (user agreed): netguard also blocks `0.0.0.0/8`, `192.0.0.0/24`, `198.18.0.0/15`; README says it is a deny list. The router's public IP and addresses after `up` stay open (S-6c). |
| F11 | Low-medium: the host terminal is under container control (OSC 52 clipboard, title) | Proposed: document a terminal profile without clipboard writes / passthrough. |
| F12 | Low: `put-files` has no secret excludes | **Known issue, deferred 2026-12-06** (user): `put-files` is the user's own command on a directory they choose. |
| F13 | Low: no storage quota; a shared render node can hang the GPU | Known issue, deferred (host resources are the user's, M-12). |
| F14 | Low: agent commits carry the host user's identity | **Decided 2026-12-06** (user: "signing in the message is my decision"): a `Co-Authored-By` trailer as Claude Code does; for other harnesses (OpenCode) the common hints (`container/agents/AGENTS.md`) ask for it. |
| F15 | Low: host units get `DISPLAY`/`XAUTHORITY` they do not need | **Done 2026-12-06** (user agreed): only the Weston unit gets `DISPLAY`/`XAUTHORITY` (`tests/test-install.py`: the gate unit has none). |

**Host change principle:** nothing is installed into the host system by the environment (user's decision 2026-12-05, H-1; until then RPM `agnt-snbx-host`). The host side runs from `~/.agnt-snbx` (a copy of the engine made by `./install.sh`, M-2) as transient `systemd --user` units (display) and one user unit, the store watcher (H-2, D-13c); dependencies are ordinary distro packages. Outside the repo the host has only: `~/.agnt-snbx` (H-1), the sandbox directories the user creates (M-4) and their registry `~/.config/agnt-snbx/sandboxes/NAME` (M-6), the optional `~/.config/agnt-snbx/task.conf`, `~/.config/agnt-snbx-vscode/sandboxes/NAME` (S-11), the `~/.local/bin/agnt-snbx`, `~/.local/bin/sandbox-task` and `~/.claude/skills/sandbox-task` links, three hooks and two deny entries in `~/.claude/settings.json` (H-3, H-7, D-13b) and the watcher unit `~/.config/systemd/user/agnt-snbx-auth-watch.service` (D-13c; all put and removed by `install.sh`), the shared Claude login store `~/.local/share/agnt-snbx/claude-auth/` (D-13b), state in `~/.local/state/agnt-snbx/` (freeze flags, the watcher log), the optional `~/.config/agnt-snbx/auth-watch.conf`, runtime directories in `$XDG_RUNTIME_DIR` (disappear by themselves), Podman images/volumes/networks `agnt-snbx*` (rootless, in the user's containers storage).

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
- No sudo package and no setuid file in the images (G-0a, 2026-12-07).
- ASan works with gcc and clang; cmake 4.5, SDL3 3.4.20, Vulkan 1.4.363, Claude Code 2.1.332.

## Table of contents (by subsystem)
<!-- index: generated by tools/req-status.py --write-index, do not edit -->
| File | Subsystem | Done `[x]` | Open (each listed) |
|---|---|---|---|
| [agent-observability.md](agent-observability.md) | Observability for the agent: picture and sound | OB-1..OB-11 | `[ ]` OB-4b |
| [agents.md](agents.md) | Agents: hints, managed settings, commit author, orchestration from the host, OpenCode | D-8b, D-5..D-10, D-12..D-13, O-1..O-4, O-6, O-9 | `[ ]` D-7b, D-8c, D-9b, D-13b, D-13c, D-13d; `[-]` D-10b, D-11, O-1b, O-2b, O-3b, O-4b, O-5, O-6b, O-7, O-8 |
| [audio.md](audio.md) | Audio | A-1..A-3 | `[ ]` A-3b; `[-]` A-4 |
| [boundary.md](boundary.md) | Container boundary and credentials | S-1..S-5, S-11..S-14 | `[ ]` S-15, S-16, S-18, S-12b, S-13b |
| [checks.md](checks.md) | Non-functional requirements and checks | N-2b, N-1..N-3, N-5..N-9, N-11, N-13..N-16 | `[ ]` N-2c, N-3b, N-4, N-8b, N-8c, N-10, N-12, N-17, N-18, N-19, N-11b |
| [display.md](display.md) | Run profiles, display, input | P-1, P-4..P-6 | `[ ]` P-2, P-6b; `[-]` P-3, P-5b |
| [exchange.md](exchange.md) | Code exchange with the host | X-6b, X-6c, X-1..X-15, X-18 | `[ ]` X-9b, X-14b, X-15b, X-16, X-17 |
| [host-package.md](host-package.md) | Host components | H-1..H-7 | `[-]` H-8 |
| [layout.md](layout.md) | Composition and layout | L-1..L-6 | `[ ]` L-4b, L-5b |
| [network.md](network.md) | Network: host and LAN closed; internet open today, allowlist by default is the goal | S-6..S-10 | `[ ]` S-6b, S-6c, S-10b, S-17 |
| [sandboxes.md](sandboxes.md) | Several sandboxes: engine, environments, named sandboxes | M-4c, M-4e, M-4d, M-6b, M-14b, M-19c, M-19d, M-2..M-7, M-12, M-14..M-19, M-22..M-23 | `[ ]` M-6c, M-8, M-12b, M-17b, M-19e, M-21, M-24, M-25, M-26, M-27; `[-]` M-1, M-4b, M-7b, M-9, M-10, M-11, M-13, M-18b, M-19b, M-20 |
| [sudo-gate.md](sudo-gate.md) | User, no sudo and the pause | G-0a, G-14, D-2..D-4 | `[ ]` G-0, G-0b, G-0c, G-0d, D-1, G-13; `[-]` D-1b, G-1, G-1b, G-2, G-2b, G-3, G-4, G-4b, G-5, G-5b, G-6, G-6b, G-7, G-7b, G-8, G-9, G-10, G-11, G-12, G-15, G-16, G-17, G-18, G-19, G-20, G-20b, G-21 |
| [toolchain.md](toolchain.md) | Toolchain | T-7b, T-1..T-10 | `[ ]` T-6b, T-7c, T-9b |
| [vscode.md](vscode.md) | VS Code | V-1..V-2 | `[ ]` V-3 |
| [history.md](history.md) | Decision history |  |  |
| [open.md](open.md) | Open questions, deferred, ideas |  |  |

**Priorities** (user 2026-12-06; `Priority:` in the row, inherited through `After:`; work order:
`tools/req-status.py`): 1 very high - to run a single agent in a sandbox; 2 high - needs the host.

- 1 very high: none
- 2 high: D-9b, G-0b (via After), G-0d (via After), L-5b, M-12b, N-2c, N-8b, N-8c, A-3b, N-3b, P-6b, S-6b, S-10b, T-9b, X-14b, X-15b, X-9b

**Open requirements** (ID, what it is, what is left; dependency order and graph:
`tools/req-status.py`; local Graphviz graph: `tools/req-status.py --dot`):

- `[ ]` **OB-4b** renderdoc frame capture ([agent-observability.md](agent-observability.md)). Left: renderdoc frame capture unsolved (the Tumbleweed build has no Vulkan on Wayland, no keyboard-less capture trigger); decide an X11/Xvfb path or accept apitrace.
- `[ ]` **D-7b** `agent run` leaves no processes behind ([agents.md](agents.md)). Left: live check (an agent run with a background task in the engine sandbox leaves nothing).
- `[ ]` **D-8c** End-to-end cycle with files ([agents.md](agents.md)). Left: a result taken out as files (`pull-files`) and the task container leg under Podman. After: X-6c, P-6b.
- `[ ]` **D-9b** Fresh-session test of the renamed `sandbox-task` skill ([agents.md](agents.md)). Left: repeat the fresh-session test with the renamed `sandbox-task` skill: it is picked up in a new session and invoked for a suitable task. Priority: 2.
- `[ ]` **D-13b** Shared Claude login store ([agents.md](agents.md)). Left: F14 in D-13d; the live check D-13d (`./install.sh` by the user, `up` of the sandboxes, one `/login`, the login seen in a second container); deferred by the user 2026-12-07 (not at the computer). After: D-13.
- `[ ]` **D-13c** Store watcher ([agents.md](agents.md)). Left: the manual host test. After: D-13b.
- `[ ]` **D-13d** Live check of the shared store ([agents.md](agents.md)). Left: one `/login`, 2-3 sandboxes with agents working through several access-token refreshes, nobody logged out; the watcher pauses the sandboxes on a planted file in an own test sandbox (an ordinary test, not a red team). After: D-13b, D-13c.
- `[ ]` **A-3b** `check` covers all A-3 audio cases ([audio.md](audio.md)). Left: `check-sandbox.sh` tests only `load-module` and `set-default-sink` (and recording): add `pactl kill-client` of another client and `paplay` of the allowed case; then a live `display` run. After: N-8c. Priority: 2.
- `[ ]` **S-15** Sandbox volumes are readable by the host user ([boundary.md](boundary.md)). Left: the interim rule H-7 (install.sh); the decision in H-8. After: X-17.
- `[ ]` **S-16** Trust is a property of the sandbox, set by the host; untrust ([boundary.md](boundary.md)). Left: design the key and the hook rules, then tests (N-15) and code; decide whether a trusted mark requires the S-17 allowlist; (4) also removes the sandbox's fetched refs `sandbox-NAME/*` and its answers (found 2026-12-08: `reset` fetches before deleting, the refs stay); with S-18 a restart is the cleanup for home. After: X-17.
- `[ ]` **S-18** Home is rebuilt at every `up`; host memory goes in one way ([boundary.md](boundary.md)). Left: the host memory dir and its format; design, tests (N-15), code, live check. After: S-16.
- `[ ]` **S-12b** More credential checks in `check`, with VS Code attached ([boundary.md](boundary.md)). Left: add to `check-sandbox.sh` (open.md Checks): `ssh-add -l` -> no agent, no host keys in `gpg -K`, `~/.docker/config.json` without `credsStore`/`credHelpers`/`auths`; run `check` live with VS Code attached.
- `[ ]` **S-13b** Token scan in `check` ([boundary.md](boundary.md)). Left: add a token scan to `check` (`~/.git-credentials`, `gh/hosts.yml`, `.npmrc`, `.pypirc`, `GH_TOKEN`/`GITHUB_TOKEN`...).
- `[ ]` **N-2c** `code` live under Podman ([checks.md](checks.md)). Left: live `code` (`reset`: X-9b). Priority: 2.
- `[ ]` **N-3b** `check` in `display` ([checks.md](checks.md)). Left: these `display` clauses in a `--display` run. After: N-8c. Priority: 2.
- `[ ]` **N-4** Changed 2026-12-09 (simplification review, finding 4; user ([checks.md](checks.md)). Left: code, live check that `perf` with PERFMON (T-10) still works under no-new-privileges, with the live check of G-0b.
- `[ ]` **N-8b** Non-cached rebuild run of the live pass ([checks.md](checks.md)). Left: `tests/manual/podman-live.sh` after a non-cached image rebuild; save the full run output in the log dir. Priority: 2.
- `[ ]` **N-8c** `--display` run of the live pass ([checks.md](checks.md)). Left: `tests/manual/podman-live.sh --display` (N-3b, A-3b); save the full run output in the log dir. Priority: 2.
- `[ ]` **N-10** Python linters ([checks.md](checks.md)). Left: the choice of linters and their config, the lint command and the pre-commit hook. After: D-7.
- `[ ]` **N-12** Security scanning of the engine ([checks.md](checks.md)). Left: choose security linters/scanners for the shell and Python code (e.g. shellcheck already runs; bandit, semgrep or similar) and when they run; package freshness stays the main measure for host git/rsync.
- `[ ]` **N-17** Offline tests run in a container, not on the bare host ([checks.md](checks.md)). Left: code of the hardening; a live run on the host (do all container tests pass in the base image; missing tools go into the image or the test goes to `tests/host/`). It answers the open question of X-18 on `tests/*`. After: X-18.
- `[ ]` **N-18** One test suite per row, no duplicates ([checks.md](checks.md)). Left: the merge (a test agent, reviewed), then N-11b. After: M-26, N-4.
- `[ ]` **N-19** No argument injection into external programs ([checks.md](checks.md)). Left: a one-time audit of `sandbox.sh`, `install.sh`, `host/`, `container/`, `tools/` (a read-only agent lists every external call with a variable argument, where the value comes from, and whether it has `--` or a check); verify live whether `podman run` accepts `--` before the image; then fixes with tests (N-15).
- `[ ]` **N-11b** Tag the remaining tests, then strict coverage ([checks.md](checks.md)). Left: tag the other tests and give the remaining rows `.
- `[ ]` **P-2** [to verify]: Vulkan (RADV) and GL (EGL) in the container ren ([display.md](display.md)). Left: experiment: Vulkan/GL frames via Weston linux-dmabuf without CPU copies, frame rate/vsync vs native.
- `[ ]` **P-6b** Task container commands live ([display.md](display.md)). Left: live `task down|shell|reset`, `put-files --task` (X-11) and `pull-files --task` (X-6), the task pids limit. Priority: 2.
- `[ ]` **X-9b** `reset` and `reset --all` live ([exchange.md](exchange.md)). Left: live `init` -> `reset` (fetch first, volume recreated) -> `reset --all`. Priority: 2.
- `[ ]` **X-14b** The installed engine reads the shared pull-exclude list ([exchange.md](exchange.md)). Left: the installed copy reads `host/task/pull-exclude` after `./install.sh`. Priority: 2.
- `[ ]` **X-15b** `sandbox-task` help after Podman; system packages in task ([exchange.md](exchange.md)). Left: confirm `sandbox-task help`/skill text after Podman and G-0d (system packages for the task container go into the image recipe, G-0d). After: G-0d. Priority: 2.
- `[ ]` **X-16** Task container without network by default ([exchange.md](exchange.md)). Left: a `sandbox-task run` mode without network (e.g. a netguard rule set or `--network none` per run), the hook may then allow offline runs; downloads only with the user's yes.
- `[ ]` **X-17** Untrusted agent text stays in podman, the OS denies the host ([exchange.md](exchange.md)). Left: the constants (haiku, 200 KB in, 40x160 out); then implementation (live check of `--tools ""` and `--strict-mcp-config` in the installed Claude Code), offline tests (test-agent, test-fetch, test-task-hook, test-install, test-sandbox-rm), a live run. After: D-7.
- `[ ]` **L-4b** A non-vacuous check of the `/work` layout ([layout.md](layout.md)). Left: a check that is not vacuous (`/work/trees` is created by `init` right before the test looks), owner `dev` on `/work`, `/work/main` after `init`.
- `[ ]` **L-5b** Recovery cases live ([layout.md](layout.md)). Left: a real logout/reboot with a sandbox in `display` (its display and audio dirs on the host tmpfs go away: what `check` and `up` do then), a stopped task container, netguard crashed while dev stays. Priority: 2.
- `[ ]` **S-6b** iptables backend and probes of the remaining ranges ([network.md](network.md)). Left: verify the backend next to netavark; probes of 100.64/10, 169.254/16, 224/4, 240/4, 0/8, 192.0.0/24, 198.18/15. Priority: 2.
- `[ ]` **S-6c** `HOST_IPS` is a snapshot at `up` ([network.md](network.md)). Left: host addresses added after `up` (VPN, public IPv4) are reachable until the next `up` (`check` would catch it); decide on a measure or defer it as a known issue.
- `[ ]` **S-10b** `ALLOW_HOST` live test ([network.md](network.md)). Left: one live test: `ALLOW_HOST` opens only the given ip:port. After: S-6b. Priority: 2.
- `[ ]` **S-17** Network by allowlist by default ([network.md](network.md)). Left: design (proxy or rules, list format, how a registry is added, what `check` verifies), tests (N-15), code, live check. After: S-6b.
- `[ ]` **M-6c** Refusals say what to do ([sandboxes.md](sandboxes.md)). Left: refusals without what-to-do: `./install.sh`, `./sandbox.sh up` hints from a sandbox directory, `compose.yaml` "run via ./sandbox.sh up"; the re-point prompt dies silently at EOF; the copied-directory refusal does not list state and volumes.
- `[ ]` **M-8** Image contract ([sandboxes.md](sandboxes.md)). Left: the contract written as the engine's own document (from the audit) and `check` verifying it.
- `[ ]` **M-12b** Own Weston/pulse per sandbox in `display`, live ([sandboxes.md](sandboxes.md)). Left: live: two sandboxes in `display` at once (two windows, two pulse instances with their D-Bus names, `down` of one keeps the other) - `podman-live.sh --display` while a working sandbox is in `display`, at the desk. Priority: 2.
- `[ ]` **M-17b** Rows still stale after the M-5 names ([sandboxes.md](sandboxes.md)). Left: N-1 (first launch without `install.sh` and `agnt-snbx new`), X-12/X-13 (`agnt-snbx-task` program name next to `sandbox-task`), open.md (old container and volume names, `sandbox.sh` wording); re-check the other rows M-17 listed when their area changes.
- `[ ]` **M-19e** The VS Code check covers a sandbox without a profile ([sandboxes.md](sandboxes.md)). Left: that test with a fresh registered sandbox without a profile. After: M-19d.
- `[ ]` **M-21** Terms and structure cleanup ([sandboxes.md](sandboxes.md)). Left: rename in requirements and code; split `sandbox.sh` when step 4 lands.
- `[ ]` **M-24** README from the user's view ([sandboxes.md](sandboxes.md)). Left: these four points (rows, then text/code).
- `[ ]` **M-25** Architecture diagram is current ([sandboxes.md](sandboxes.md)). Left: these points; a rendered look in both themes.
- `[ ]` **M-26** Leftover compatibility code goes ([sandboxes.md](sandboxes.md)). Left: code.
- `[ ]` **M-27** The task container is an ordinary sandbox ([sandboxes.md](sandboxes.md)). Left: design details (where the task sandbox dir lives, how `sandbox-task` finds it), tests (N-15), code, live check. After: M-26.
- `[ ]` **G-0** No sudo in the containers; root work is done from the host ([sudo-gate.md](sudo-gate.md)). Left: the live check of G-0b.
- `[ ]` **G-0b** Host side without the gate ([sudo-gate.md](sudo-gate.md)). Left: live check after the next `./install.sh` and `up` (with D-13d). Priority: 2.
- `[ ]` **G-0c** Docs without sudo ([sudo-gate.md](sudo-gate.md)). Left: the gate wording outside `docs/requirements/` found by the docs review 2026-12-07: README (U10 frozen instead of paused, U11 the "gated" definition and gate phrasing, U15 `sandbox-task help` without a root switch), the AGENTS_BRIEF status legend with `[-]` and one deferral rule (D18, D19).
- `[ ]` **G-0d** No root command ([sudo-gate.md](sudo-gate.md)). Left: live check with D-13d (`./install.sh`, `up`: `sudo` prints the new hint, `root`/`task root` refused; `tests/manual/podman-live.sh` step 8). After: G-0b. Priority: 2.
- `[ ]` **D-1** A single user dev (uid/gid 1000) for agents and VS Code. No ([sudo-gate.md](sudo-gate.md)). Left: live check (G-0b).
- `[ ]` **G-13** Manual pause ([sudo-gate.md](sudo-gate.md)). Left: live check (G-0b).
- `[ ]` **T-6b** Shader-language extension for VS Code ([toolchain.md](toolchain.md)). Left: add a shader-language extension to the attached config (choose the extension ID).
- `[ ]` **T-7c** Two interactive agents in tmux windows ([toolchain.md](toolchain.md)). Left: one recorded run of two agents started by hand in parallel worktrees and tmux windows (not `agent run`). After: T-7b, L-4b.
- `[ ]` **T-9b** Build cache under Podman: reset command and timing ([toolchain.md](toolchain.md)). Left: the command to reset the buildah cache mounts (to verify); rebuild timing under Podman. After: N-8b. Priority: 2.
- `[ ]` **V-3** The main work scenario ([vscode.md](vscode.md)). Left: README Scenarios: VS Code inside the container as the first row; orchestration from the host as the second. After: D-7.

**Deferred requirements** (`[-]`, put off on purpose; ID, what it is, why deferred):

- `[-]` **D-10b** Provider warning in the rebuilt image and sessions ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: after the image rebuild, check the warning text is in managed memory/OpenCode instructions and loaded into the sessions. After: O-4b.
- `[-]` **D-11** More harnesses ([agents.md](agents.md)). Deferred: waits for M-11 (user 2026-12-07); left then: which harnesses (the user's choice), their adapters. After: M-11.
- `[-]` **O-1b** OpenCode pin: freshness, size and a non-cached build ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: the version is current at the time of the next build; binary path; no optional runtime deps / size; a real non-cached `podman build` of the pin. After: N-8b.
- `[-]` **O-2b** A project config cannot weaken the OpenCode system policies ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: test that a project `opencode.json` in `/work` cannot weaken the system `policies` deny in the target execution mode (`opencode debug config`).
- `[-]` **O-3b** OpenCode push deny in a real session; bypasses recorded ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: a real autonomous/non-interactive OpenCode session trying `git push` is blocked; record the bypasses (non-shell publish paths, direct API via an arbitrary script) covered by S-13 and the network boundaries. After: O-2b, S-13b.
- `[-]` **O-4b** OpenCode instructions reach the prompt ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: prove in a real OpenCode V2 session that AGENTS.md reaches the prompt (debug config shows the config but does not guarantee injection into the prompt).
- `[-]` **O-5** (superseded by G-0) OpenCode does not weaken the sudo gate ([agents.md](agents.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns. After: O-2, S-13b.
- `[-]` **O-6b** OpenCode checks: version pin, policy reference, credential s ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: compare the version with the pin, deny/policy files with the image reference, scan XDG/OpenCode dirs for credentials.
- `[-]` **O-7** OpenCode documentation ([agents.md](agents.md)). Deferred: all OpenCode tasks are put off (user 2026-12-08); left then: README section: running OpenCode, config/logs, updating the pin, differences from Claude Code. After: O-1, O-2, O-3.
- `[-]` **O-8** OpenCode writes its own requirements ([agents.md](agents.md)). Deferred: waits for parallel sandboxes and a decision on cross-provider runs (user 2026-12-07); left then: the run and the decision on the draft. After: M-12, D-10.
- `[-]` **A-4** Fallback options ([audio.md](audio.md)). Deferred: needed only if A-3 fails (user 2026-12-07); left then: fallback only if A-3 fails; close as not needed once A-3b passes. After: A-3b.
- `[-]` **P-3** X-only clients (if needed): rootful Xwayland inside the cont ([display.md](display.md)). Deferred: only if X-only clients are needed (user 2026-12-07); left then: Xwayland inside the container if needed.
- `[-]` **P-5b** Gamepads ([display.md](display.md)). Deferred: not planned (user 2026-12-06; deferred 2026-12-07); left then: the `devices:` mechanism (open.md).
- `[-]` **H-8** Target: an isolated host agent plus a broker ([host-package.md](host-package.md)). Deferred: the target architecture; until then the curtain H-7 and the known issue S-15 (user 2026-12-07); left then: design the broker API and the isolation of the host agent; decide.
- `[-]` **M-1** Terms ([sandboxes.md](sandboxes.md)). Deferred: terms cleanup after the renames, not now (user 2026-12-07); left then: terms used consistently in code and docs once the M-17 rewrites are done. After: M-17b, M-21.
- `[-]` **M-4b** `--recipe` / `RECIPE` ([sandboxes.md](sandboxes.md)). Deferred: part of the multi-environment restructuring (M-10), not now (user 2026-12-07, follows the deferred rows); left then: `RECIPE`/`--recipe` (M-21, M-8..M-10). After: M-21, M-10.
- `[-]` **M-7b** Environment/recipe column in `list` ([sandboxes.md](sandboxes.md)). Deferred: depends on recipes (M-4b, M-10), not now (user 2026-12-07, follows the deferred rows); left then: the environment/recipe column of `list` (M-21). After: M-4b.
- `[-]` **M-9** Distro-specific code only in environment recipes ([sandboxes.md](sandboxes.md)). Deferred: part of the multi-environment restructuring (M-10), not now (user 2026-12-07, follows the deferred rows); left then: move distro-specific code into `environments/` and per-base adapters; offline grep test. After: M-8, M-10.
- `[-]` **M-10** Where environments live and how images are built ([sandboxes.md](sandboxes.md)). Deferred: a large restructuring of the images, not now (user 2026-12-07); left then: `environments/tumbleweed`, engine-appended final stage (the `sudo` hint, hints, harden), image tags, task image on the same final stage; rewrite the rows this changes (from M-17): T-1, T-9 (base digest, zypper cache: into `environments/tumbleweed`), T-8 (image names, harden), N-4 (reference per image), the image part of S-4. After: M-8, M-21.
- `[-]` **M-11** Agent harnesses are pluggable ([sandboxes.md](sandboxes.md)). Deferred: a large restructuring (harness adapters), not now (user 2026-12-07); left then: harness adapter boundary; harness checks from the adapter; rewrite the rows this changes (from M-17): D-4, D-6, O-1, O-6 (harness checks move to the adapter). After: M-8.
- `[-]` **M-13** (superseded by G-0) Gate per sandbox (MODE=strict): one daem ([sandboxes.md](sandboxes.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns. After: M-4, M-7.
- `[-]` **M-18b** The user's `ask` rule for `agnt-snbx root` ([sandboxes.md](sandboxes.md)). Deferred: superseded by G-0d (no root command, user 2026-12-07).
- `[-]` **M-19b** M-2 and M-11 offline tests; tests per built-in recipe ([sandboxes.md](sandboxes.md)). Deferred: tests of the deferred M-11 and of recipes (M-10); the M-2 offline test exists (test-install) (user 2026-12-07, follows the deferred rows); left then: M-2 and M-11 offline tests; tests per built-in recipe (M-21). After: M-11, M-21.
- `[-]` **M-20** (superseded by G-0) Test sandbox for gate tests (user's deci ([sandboxes.md](sandboxes.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **D-1b** (superseded by G-0) check for NOSETENV, empty env_keep and t ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-1** (superseded by G-0) The control point is a sudo approval plu ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-1b** (superseded by G-0) Checks of the gate plugin's environment ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-2** (superseded by G-0) Data for the decision: argv, basename(ar ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-2b** (superseded by G-0) A real parent chain in gate show, live ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-3** (superseded by G-0) Auto-deny (no prompt, no pause): <br>- a ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-4** (superseded by G-0) The gate plugin (lists, limits, timeouts ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-4b** (superseded by G-0) N-4 on a rebuilt image; the PAM config h ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns. After: N-8b.
- `[-]` **G-5** (superseded by G-0) Request: file /run/sudo-gate/requests/<n ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-5b** (superseded by G-0) Offline test of gate request writing. Do ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-6** (superseded by G-0) Waiting: polling /run/sudo-gate/answers/ ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-6b** (superseded by G-0) Live gate sequence under Podman (Podman ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-7** (superseded by G-0) Auto-deny is notified via a root file <n ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-7b** (superseded by G-0) Checks of the other deny hints and the ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-8** (superseded by G-0) Directories: $XDG_RUNTIME_DIR/agnt-snbx- ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-9** (superseded by G-0) File checks (uid 1000 is the same in the ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-10** (superseded by G-0) Daemon: transient systemd --user unit ag ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-11** (superseded by G-0) No window (decision 2026-12-06, user; it ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-12** (superseded by G-0) .denied -> notify-send with escaping of ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-15** (superseded by G-0) Decision from any channel (user's decisi ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-16** (superseded by G-0) Console: agnt-snbx gate list \| show <no ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-17** (superseded by G-0) No mode (decision 2026-12-06: console on ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-18** Agent reviewers - architecture only, not implemented ([sudo-gate.md](sudo-gate.md)). Deferred: scanner/decider agents later (user 2026-12-07); left then: scanner/decider agents later; keep the hooks (`show --json` untrusted, `by` field).
- `[-]` **G-19** (superseded by G-0) Confirmation code instead of y (user's d ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-20** (superseded by G-0) Programs and options that run other code ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
- `[-]` **G-20b** More programs and options that run other code ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in containers, user 2026-12-07); needed again only if sudo returns.
- `[-]` **G-21** (superseded by G-0) Two modes: MODE=normal (default) has no ([sudo-gate.md](sudo-gate.md)). Deferred: superseded by G-0 (no sudo in the containers, user 2026-12-07; gate removed by G-0a/G-0b); needed again only if sudo returns.
<!-- /index -->

Each file is self-contained within its subsystem. A new requirement goes into the file of its subsystem; if there is no such subsystem - a new file (its `# ` heading = the subsystem name). The table above is generated (`tools/req-status.py --write-index`, N-7), never edited by hand.
