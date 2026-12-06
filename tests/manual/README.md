# Manual tests (N-6)

Tests that need a human: a decision in the gate console, a look at the screen, a password, or a
change of the user's home (`~/.agnt-snbx`, `~/.claude`). Everything else is automated in the
script; the human only does what the script asks and answers its questions. Each script
prints `PASS`/`FAIL` per check and `Result: N passed, M failed` at the end (exit code 0 only
if nothing failed). Run from anywhere; the scripts `cd` to the repo themselves.

Offline tests without a human are in `tests/` (`python3 -I tests/test-*.py`).

## gate-console.sh -- sudo gate decisions from the console with the confirmation code (G-15, G-16, G-19)
<!-- req: G-16 G-19 M-20 -->

**Run:** `tests/manual/gate-console.sh` (no arguments).

**Changes your environment:** nothing of the working sandboxes (M-20): it creates a throwaway
headless sandbox `t<random>g` in a temporary directory (fresh volumes, refuses if they exist or hold
agent logins), with its own gate daemon and a free noVNC port, and removes it at the end (also on
Ctrl-C). It does not run `./install.sh` (that stops the gate daemons of all sandboxes): it refuses
if `~/.agnt-snbx` differs from `host/`.
**The script plays the user** (user 2026-12-06: a test without model calls is an ordinary test,
anyone may run it, an agent too): it reads each code with `gate show` and types it itself, only for
its own requests (a unique marker of the run in the reason and the exact command); requests of
agents are never touched (G-18). Fully automatic, no questions. Step D answers the first request
`watch --all` shows, so it fails if any other request is pending (a foreign one would get a wrong
code = deny, never allow: codes are per request).

**Needs:** the images built, `~/.agnt-snbx` up to date (`./install.sh`).

| Step | The script does | The script checks |
|---|---|---|
| 0 | `new`, `up headless` of `t<random>g` | fresh volumes, no agent logins; the gate daemon runs without `GATE_UI` (new code, no window) |
| A | `gate allow N CODE` with the code from `show`, in upper case | the code is 4 letters without i/l; container gets `id -u` = 0 |
| B | `gate allow N` with a wrong code | refused; the container gets the "declined root" hint |
| C | `show --json`, `deny --by live-test` | fields under `untrusted`, no code; the container gets deny; daemon log `decided by live-test` |
| D | `gate watch --all` from `/`, input: `rold` in the Cyrillic layout, then the code | container gets root; watch printed the sandbox name, "not 4 Latin letters (keyboard layout?)", `got 'CODE'`, `allow sent` |

Different commands per step: a repeat of a denied argv+cwd within 10 s is auto-denied (G-10).

## gate-console-only.sh -- console-only gate mode, no window (G-17), fully automatic

**Out of date since 2026-12-06:** it expects `agnt-snbx.conf` in the engine repo (single-sandbox
layout), `GATE_UI` and `y` in `watch` (both gone: G-17, G-19); it is kept unchanged (approved at
c998938) and is rewritten for the test sandbox with M-20. Do not run it.

**Changes your environment:** runs `GATE_UI=console ./sandbox.sh up` (restarts the gate daemon in
console mode; `agnt-snbx.conf` is not changed) and at the end, also on Ctrl-C, `./sandbox.sh up` to return
to the mode from `agnt-snbx.conf`. **Approves its own test request** (`sudo id -u` with a test reason) via
`gate watch`: run it yourself, an agent does not decide on gate requests (G-18).

**Needs:** the sandbox up, a graphical session (D-Bus notifications). No questions are asked.

| Step | The script does | The script checks |
|---|---|---|
| 0 | `GATE_UI=console ./sandbox.sh up`; starts `dbus-monitor` for notifications | the daemon runs with `GATE_UI=console` |
| A | `printf 'y\n' \| ./sandbox.sh gate watch`; `sudo id -u` in the container | no window process while waiting; container gets 0; watch printed the reason and sent allow |
| B | the same with an empty answer (Enter); `sudo id -g` | no window process; container gets the "declined root" hint; watch sent deny |
| - | - | a `sudo-gate: request waits` notification per request; daemon log `decided by console` twice |

## podman-live.sh -- live verification pass after the Podman switch (N-8), fully automatic

**Run:** `tests/manual/podman-live.sh SANDBOX_DIR [--display]` (for example `~/sandboxes/ourgame`).

**Changes your environment:** rebuilds the images (cached), `agnt-snbx up` in the profile
from the sandbox's `agnt-snbx.conf`, starts the task container, recreates the dev containers twice (`down`/`up`, a
stopped dev, `stop-host`/`up`; volumes stay), runs `init`/`fetch` with a temporary project repo
(`REPO` from the environment; `/work/main` is removed afterwards if the run created it), and files `/work/inbox/n8<pid>`,
`/work/n8<pid>.marker`, `/home/dev/.n8<pid>.marker`. It ends with the sandbox up in the profile
from its `agnt-snbx.conf`. **No gate request is approved** (only the auto-denied `sudo` of `check`).

**Who runs it:** the user, or an agent after the user confirms the whole run (it approves no gate
request and does not touch the home directory, N-6). Each command line shows its time, each step
its total.

**Needs:** the sandbox images buildable (internet), a sandbox directory (`agnt-snbx new`). `--display`: also the
`display` profile (a Weston window opens; run it at the desk). No questions are asked; logs of
every command go to `SANDBOX_DIR/sandbox-out/n8-<date>/`.

| Step | Requirements (what) |
|---|---|
| 1 `up` | N-4 (root reference rebuilt), T-8 (two images), L-5 (lifecycle via `sandbox.sh`), T-9 (prints the cached rebuild time) |
| 2 `check` | N-3 (checks inside dev), S-2 (caps, no engine socket), S-6/S-9 (netguard rules, DNS), N-4 (root reference), G-8 (gate dir = daemon dir) |
| 3 `task up`, `task check` | P-6 (task container), T-8 (base image without graphics) |
| 4 limits and mounts | S-4 (`pids.max`, `oom_score_adj`), G-8 (requests rw / answers ro, nosuid, nodev) |
| 5 identity and tools | D-6 (git identity = host user, only name/email), O-1 (OpenCode version = pin), L-4 (`/work/trees`, `/work/main`) |
| 6 round trip with a temporary repo | X-2 (git transport), X-9 (`init`, `fetch`), D-6 (agent commit author), L-4 (`/work/main` after `init`) |
| 7 put/pull files | X-11 (owner dev, setuid stripped, symlink skipped, no overwrite without `--force`, bad name), X-6 (pull without symlinks/setuid, `..` and absolute paths rejected) |
| 8 freeze/thaw | G-13 (manual pause), N-2 (subcommands) |
| 9 recreate | D-3 (`/work` survives, changes outside volumes do not), D-4 (`/home/dev` survives) |
| 10 stopped dev | L-5 (`up` after a relogin removes stopped containers first) |
| 11 stop-host, up, check | N-2, H-2 (host units come back) |
| 12 `--display` | A-3 (sound restrictions in `check`), P-* (Weston) |

Not covered (stay `[~]` with their own `Left:`): G-1 extra plugin checks,
D-1 `sudo -l` view, S-12 extra credential checks, S-1 interactive `shell`.

## multi-sandbox.sh -- several sandboxes at once (M-12, M-14, M-19), fully automatic

**Run:** `tests/manual/multi-sandbox.sh` (no arguments; other sandboxes such as `ourgame` may stay up).

**Changes your environment:** creates two throwaway sandboxes `t<random>a`/`t<random>b` in a temporary
directory with free noVNC ports, starts them in `headless` (own gate daemons), runs `check` in both,
tries `up` with a taken port, then `rm` of both (containers, volumes, network, gate units, registry
entries). **No gate request is approved**, so an agent may run it like the N-8 run.

| Step | Requirements (what) |
|---|---|
| 1 `new`, `up` x2 | M-4 (sandbox directory), M-12 (own `VNC_WEB_PORT`) |
| 2 names and labels | M-5 (derived names, `agnt-snbx.sandbox` label), M-13 (gate daemon per sandbox) |
| 3 `check` x2 | M-14 (other sandbox closed, mounts of this sandbox only), S-5 (noVNC on its own port) |
| 4 taken port | M-12 (`up` refuses with a hint, the other sandbox keeps running) |
| 5 `list`, `rm` | M-6 (`rm` removes everything but the directory), M-7 (`list`) |
