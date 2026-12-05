# Several sandboxes: engine, environments, named sandboxes (M-*)

Part of the environment requirements; general topics (goal, threat model, risks) - [README.md](README.md).
User's decisions 2026-12-05: this repo becomes a **template/engine**; independent sandboxes are
created from it per project, because projects need different environments (packages that conflict,
later different distros). Status of all rows: design, nothing implemented yet.

## Terms

| Status | ID | Requirement |
|--------|----|------------|
| [ ] | M-1 | **Terms.** **Engine** - this repo (`sandbox.sh` -> `agnt-snbx` CLI, compose files, netguard, sudo gate, checks, host components), installed into `~/.agnt-snbx` by `install.sh` (H-1). **Environment** - an image recipe: a base image that satisfies the image contract (M-6) plus project packages and agents; several sandboxes may use one environment (one image, built once, layers shared on disk). **Sandbox** - an instance of an environment for one project: its own containers (dev + netguard), volumes (`/work`, `/home/dev` with agent logins), network, gate daemon, ports, VS Code profile; one project repo in `/work/main` as today (X-*). Another project with the same environment = another sandbox from the same image (no rebuild); with a different environment = a sandbox of another environment. |

## Creating and addressing a sandbox

| Status | ID | Requirement |
|--------|----|------------|
| [ ] | M-2 | **Sandbox directory, created by a script** (not a copy of the engine): `agnt-snbx new DIR --name NAME [--env ENV] [--repo PATH]` creates `DIR` with a config file `agnt-snbx.conf` (ASCII `key=value`: `NAME`, `ENV`, `GAME_REPO`, `PROFILE`, ports) and the sandbox's own runtime `.env` (L-5 keys). The engine is not copied: fixes of the engine reach all sandboxes (images are rebuilt by the next `up`). The user may keep `DIR` in git; it holds no secrets. |
| [ ] | M-3 | **Name = sandbox ID**, chosen at creation (user's decision 2026-12-05, not a path hash: readable in the gate window and `podman ps`, survives moving the directory): `[a-z][a-z0-9-]{0,19}`, unique among the user's sandboxes. Every resource name is derived from it: compose project and network `agnt-snbx-NAME`, containers `agnt-snbx-NAME-dev` / `agnt-snbx-NAME-netguard`, volumes `agnt-snbx-NAME-work` / `agnt-snbx-NAME-home`, gate directory `$XDG_RUNTIME_DIR/agnt-snbx-NAME-gate`, units `agnt-snbx-NAME-sudo-gate`/`-weston`/`-pulse`, VS Code profile `~/.config/agnt-snbx-vscode/NAME`. No code may use a fixed `agnt-snbx-dev` etc. |
| [ ] | M-4 | **Registry**: `~/.agnt-snbx/sandboxes/NAME` -> link to the sandbox directory; `new` refuses a name already registered to another existing directory; a command run from a moved directory re-points the link (same name, same volumes). `agnt-snbx rm` (with confirmation, like `reset`) removes containers, volumes, units and the registry entry, not the directory. |
| [ ] | M-5 | **git-style CLI** (user's decision 2026-12-05): `agnt-snbx` (link in `~/.local/bin`, H-3) finds the sandbox by walking up from the current directory to `agnt-snbx.conf`; `-C DIR` or `--sandbox NAME` from anywhere; `agnt-snbx list` - all sandboxes with directory, environment and state. Subcommands are today's `sandbox.sh` commands (`up`, `down`, `shell`, `root`, `code`, `push`, `fetch`, `pull-files`, `put-files`, `gate ...`, `freeze`, `thaw`, `reset`, `check`) acting on that one sandbox. Engine-wide commands: `new`, `list`, `rm`, `task ...` (M-12), `stop-host`. |

## Environments and the image contract

| Status | ID | Requirement |
|--------|----|------------|
| [ ] | M-6 | **Image contract** (user's decision 2026-12-05: the base image can be anything that satisfies our interface; today only the current Tumbleweed base is implemented, but no architectural decision may exclude other bases). A sandbox image must provide **[to verify: complete list from the current image and scripts]**: user `dev` uid/gid 1000 with home `/home/dev`; `/work` writable by `dev`; `sudo` that talks to the host gate by the G-5/G-6 file protocol (today: sudo >= 1.9 with the python approval plugin `sudo_gate.py`); `bash`, `git` (exchange `ext::podman exec ... git`, X-*), `tar` (put/pull), the tools `check-sandbox.sh`/`check-root.sh` need; the entrypoint contract (P-*: what the headless profile runs); at least one agent harness installed through its adapter (M-15). The contract is written down as a document + checks (`check` verifies it, N-*). |
| [ ] | M-7 | **Distro-specific code only in environment recipes.** Engine code (CLI, compose, gate daemon, checks, netguard) must not assume zypper, Tumbleweed paths or package names; what the engine adds to every image (sudo config + gate plugin, harden step, agent hints/managed settings) is either distro-neutral or has one adapter per supported base. Audit of today's `container/` (`Dockerfile.base`, `Dockerfile`, `harden.sh`, `sudo/`) against this - first step of the implementation. |
| [ ] | M-8 | **Where environments live**: built-in environments in the engine (today one: `tumbleweed` = current `Dockerfile.base` + `Dockerfile`), custom ones in the sandbox directory (`DIR/environment/Dockerfile`, usually `FROM` a built-in one plus project packages). Image tags `agnt-snbx-env-ENV:latest` (built-in, shared by all sandboxes using them) and `agnt-snbx-NAME-dev:latest` (custom layer of one sandbox). The netguard image stays one for all sandboxes. |

| [ ] | M-15 | **Agent harnesses are pluggable** (user's decision 2026-12-05: Claude Code today, other harnesses must be possible; OpenCode already exists, O-*). A harness is an adapter with: install step in the environment recipe (pinned version, T-*), root-owned managed settings that keep it inside the sandbox rules (no push, D-5), the hints file it reads (`CLAUDE.md`, `AGENTS.md`, ...: sudo gate and `SUDO_GATE_REASON`, STOP format, exchange), where its login/state lives in `/home/dev` (survives in the home volume, wiped by `reset --all`), and its own checks (managed settings readable by `dev`, autonomous mode configured). An environment lists the harnesses it installs; engine code (CLI, gate, checks, `code`, `shell`) must not assume a particular harness: harness-specific checks and hints come from the adapter. Common text of the hints (gate, STOP, exchange) has one source, rendered into each harness's file, so they do not drift (today `container/claude/CLAUDE.md` and `container/opencode/AGENTS.md` are kept in sync by hand). |

## Running sandboxes in parallel

| Status | ID | Requirement |
|--------|----|------------|
| [ ] | M-9 | **Several sandboxes up at the same time** (user's decision 2026-12-05). Each has its own netguard and network (S-6..S-10 per sandbox), its own gate daemon and directory (M-10), its own noVNC port on `127.0.0.1` (allocated at `new`: the first free from 6080, stored in `agnt-snbx.conf`, S-5), and in the `display` profile its own Weston window and pulse instance (socket names with `NAME`) **[to verify: two Weston instances on the X11 host, GPU shared by two sandboxes]**. `stop-host` stops the units of all sandboxes. |
| [ ] | M-10 | **Gate per sandbox**: one daemon unit per sandbox (`agnt-snbx-NAME-sudo-gate`, the same `~/.agnt-snbx` code, the container and directory passed as parameters), so a sandbox can only ever reach its own daemon and directory. The window title and `gate list/show/watch` show the sandbox name ("sandbox game-a requests root"); `agnt-snbx gate ...` acts on the current sandbox. G-8..G-17 apply per sandbox unchanged. |

## The rest

| Status | ID | Requirement |
|--------|----|------------|
| [ ] | M-11 | **Migration of the current sandbox** (user's decision 2026-12-05): it becomes the first named sandbox (e.g. `ourgame`); the contents of the volumes `agnt-snbx-work` and `agnt-snbx-home` (agent logins) are copied into `agnt-snbx-ourgame-work`/`-home`; the old containers and volumes are removed only after the user checks the new sandbox. |
| [ ] | M-12 | **Task container stays one, shared** (X-12, `sandbox-task` for the host agent's foreign code); its names do not change. A task container per sandbox (from that sandbox's image) is an idea in open.md. |
| [ ] | M-13 | **Host agent hooks** (H-5): `task-hook` asks on any `agnt-snbx` command except `task`-only paths already covered by X-13 (`sandbox-task run/put/pull`); the `ask` rules for `root` and `task up --allow-root` are extended to `agnt-snbx`. |
| [ ] | M-14 | **Engine tests run for every built-in environment** (offline tests in `tests/`, `check` of a sandbox, manual tests N-6); a second built-in environment is added only together with its checks passing. Multi-sandbox behavior is tested automatically (N-6: manual testing minimized): a test creates two throwaway sandboxes (`t-<random>`), checks derived names, isolation between them (network, gate directories, volumes), parallel `up`, `list`, `rm`, and removes them; it is run by the user because it starts host units and approves its own gate requests. |
