# Audit of the current image code for several sandboxes and bases (2026-12-05)

Implementation step 2 of [sandboxes.md](../requirements/sandboxes.md): every file mapped to its
future place (M-9, M-10), the image contract as the code uses it today (M-8) and the harness
adapter boundary (M-11). Facts were collected by a read-only agent and spot-checked against the
code. File names without line numbers on purpose: they move in the next steps.

## 1. Where each file goes

| Today | Future place | Notes |
|---|---|---|
| `container/Dockerfile.base`: pinned Tumbleweed base, zypper, packages, `python3` link, user `dev`, `/work`, root locked | `environments/tumbleweed` (base stage, tag stays `agnt-snbx-base` for the task image, M-15) | `umask 022` via SUSE-only `/etc/bash.bashrc.local`; `/usr/share/agnt-snbx` created in the package step |
| `Dockerfile.base`: Claude Code and OpenCode install (pinned ARGs) | harness adapters, install step listed by the environment (M-11) | |
| `Dockerfile.base`: sudoers, sudo.conf, `sudo_gate.py`, `/run/sudo-gate/*`, `visudo -c` | engine final stage (M-10) | |
| `Dockerfile.base`: harness hints/settings to `/etc/claude-code`, `/etc/opencode`, `/usr/share/agnt-snbx/opencode` | engine final stage, files from the adapters | |
| `Dockerfile.base` and `Dockerfile`: `harden.sh` run, `USER dev`, `WORKDIR /work`, `CMD`/`ENTRYPOINT` | engine final stage | today harden runs **twice** (end of base and end of dev image); the appended final stage replaces both |
| `container/Dockerfile`: graphics/audio/headless-X packages | `environments/tumbleweed` (dev stage) | display profile needs them |
| `Dockerfile`: example `sdl3-input-test` build, `agnt-snbx-capture` + PipeWire drop-ins, `entrypoint.sh` | engine parts for the profiles (capture, entrypoint), example stays with the environment | file contents are distro-neutral |
| `container/harden.sh` | engine final stage | `rpm -qa` = per-base package query; reference hash list mixes engine, distro paths (`/usr/libexec/sudo/sudo/*.so`, `/usr/lib/pam.d/sudo`) and harness files |
| `container/check-root.sh` | engine check | distro-neutral (reads harden's outputs) |
| `container/check-sandbox.sh` | engine check + adapter checks | OpenCode block and managed-settings block move to the adapters; `rpm -qa`/`rpm -q` in the task "no graphics" check = per-base query |
| `container/sudo/*` | engine final stage | sudoers replaces the base's file entirely; PAM service `sudo` must exist |
| `container/claude/*`, `container/opencode/*` | harness adapters | hints nearly identical (section 4) |
| `container/capture/*`, `container/pulse-raw-record.py` | engine profile parts | |
| `container/netguard/*` | netguard, engine-owned, own pin | exempt from M-9 |
| `compose*.yaml`, `sandbox.sh`, `install.sh`, `host/*` | engine host side | `install.sh` and `host/task/*` are Claude Code **host** integration, not a sandbox harness |

## 2. Distro-specific code outside netguard (M-9)

- Base recipe (allowed there): Tumbleweed digest, zypper and its cache, package names, `/usr/bin/python3.13` link, `/etc/bash.bashrc.local`.
- Engine code that must become neutral or per-base:
  - `harden.sh`: `rpm -qa` reference; hashed paths `/usr/libexec/sudo/sudo/sudoers.so`, `python_plugin.so`, `/usr/lib/pam.d/sudo`; `/usr/bin/sudo` as the only setuid file (usr-merge layout).
  - `check-sandbox.sh`: `rpm -qa` package regex and `rpm -q bash` in the task image check.
  - `container/sudo/sudoers`: comment about `/usr/etc`; `pam_acct_mgmt` needs the PAM `sudo` service.
  - Hints (`CLAUDE.md`, `AGENTS.md`): "install with `sudo zypper -n in ...`" - the package command comes from the environment.
- Host side (Tumbleweed host is a stated assumption, not part of M-9): README install lines, `/usr/bin/weston`, `/usr/bin/pipewire-pulse`, hint text in `host/task/sandbox-task`.

## 3. Image contract as used today (M-8)

- **User and dirs**: user `dev`, uid/gid = host user via `keep-id` (**1000 hard-coded** in `compose.yaml`, `compose.task.yaml`, check lists of `check-sandbox.sh`, although `Dockerfile.base` has `USER_UID` ARGs); home `/home/dev` (volume), `/bin/bash`; `/work` owned by `dev` with `main`, `trees`, `inbox`; root password locked; `/run/user/<uid>` tmpfs from compose; `/run/tmux` 1777.
- **sudo and gate**: `/usr/bin/sudo` >= 1.9 with `python_plugin.so` and `sudoers.so`, python module `sudo` (Tumbleweed: `sudo-plugin-python`), `python3`, `visudo`, PAM service `sudo`; engine files `/etc/sudoers`, `/etc/sudo.conf`, `/usr/libexec/agnt-snbx/sudo_gate.py`; mount points `/run/sudo-gate/requests` (rw) and `answers` (ro).
- **harden**: `find`, `chmod`, `getcap`/`setcap`, `sha256sum`, `xargs`, `sort`, `sed`, package query; writes `/usr/share/agnt-snbx/{setuid.txt,rpm-qa.txt,reference.sha256}`.
- **Exchange**: `bash`, `sh`, `git`, `rsync` (both ends), `mkdir`, `test`.
- **Checks**: `awk`, `grep`, `sed`, `find`, `mktemp`, `timeout`, `curl`, `getent`, `ip`, `capsh`, `git credential`, `python3`, `tmux` (for `shell`); optional `gpg-connect-agent`; profile/toolchain items: `perf` (T-10), `vulkaninfo`, `pactl`/`pacat`, `agnt-snbx-capture`, `agnt-snbx-input-test`.
- **headless profile**: `/usr/local/bin/agnt-snbx-entrypoint`, `Xvfb`, `x11vnc`, `websockify`, `/usr/share/novnc` (distro path), port 6080.
- **display profile**: Wayland and Pulse clients (SDL3, Mesa/Vulkan), `/dev/dri` + `RENDER_GID` (default 488).
- **Harness**: at least one (section 4).

## 4. Harness boundary (M-11)

- Engine code that assumes a harness today: `Dockerfile.base` (install, config copies, `chmod` of their dirs), `harden.sh` (4 harness files in the reference hash list), `check-sandbox.sh` (OpenCode block, Claude managed-settings block), `tests/manual/podman-live.sh` (OpenCode pin, `~/.claude`). `sandbox.sh`, compose files and the gate plugin have no harness references.
- An adapter therefore provides: install step (pinned), root-owned config/managed settings and their paths, hints file and its path, files to add to the harden reference, its checks, its state dir in `/home/dev`.
- Hints: `container/claude/CLAUDE.md` and `container/opencode/AGENTS.md` differ by **one line** (AGENTS.md: "Do not work around the restrictions of the sandbox and the sudo gate; do not look for host secrets/tokens"). One common source plus per-harness additions removes the drift; whether Claude should get that line too is a separate question.
- Host integration (`install.sh` hooks in `~/.claude/settings.json`, `host/task/*`, skill) is the host agent's side, outside M-11.

## 5. Hard-coded names for the NAME step (M-5, M-13)

- `agnt-snbx-dev`: `sandbox.sh` uses `$DEV`; hard-coded in compose, the **gate daemon** (`CONTAINER`, also in its window text) and the manual tests.
- `agnt-snbx-netguard`: compose (`userns_mode: container:...`), `sandbox.sh` stale check by name.
- `agnt-snbx-task`, `agnt-snbx-task-netguard`, `agnt-snbx-base`: compose.task, `sandbox.sh`, `host/task/sandbox-task`, check messages.
- Volumes `agnt-snbx-work`, `agnt-snbx-home`, `agnt-snbx-task-{work,home}`; networks and compose projects `agnt-snbx`, `agnt-snbx-task`.
- Host: unit `agnt-snbx-sudo-gate` and its dir (`GATE_DIR`, daemon `BASE`), `agnt-snbx-weston`, `agnt-snbx-pulse`, `~/.agnt-snbx`, `~/.config/agnt-snbx-vscode`, `sandbox-out/`.
- `.env` is the shared state store (`COMPOSE_FILE`, `PROFILE`, `GATE_DIR`); `GAME_REPO` and `--env` exchange (M-3).
