# Manual tests (N-6)

Tests that need a human: a decision in the gate console, a look at the screen, a password, or a
change of the user's home (`~/.agnt-snbx`, `~/.claude`). Everything else is automated in the
script; the human only does what the script asks and answers its questions. Each script
prints `PASS`/`FAIL` per check and `Result: N passed, M failed` at the end (exit code 0 only
if nothing failed). Run from anywhere; the scripts `cd` to the repo themselves.

Offline tests without a human are in `tests/` (`python3 -I tests/test-*.py`).

## gate-console.sh -- sudo gate decisions from the console with the confirmation code (G-15, G-16, G-17, G-19)
<!-- req: G-16 G-17 G-19 M-20 -->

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
| D | `gate watch --all` from `/`, input: `rold` in the Cyrillic layout, then the code | container gets root; watch printed the sandbox name, the reason as UNVERIFIED, "not 4 Latin letters (keyboard layout?)", `got 'CODE'`, `allow sent` |
| E | (`dbus-monitor` on the session bus from step 0; skipped without one) | a desktop notification per request, naming the sandbox and the console, with none of the codes (G-17) |

Different commands per step: a repeat of a denied argv+cwd within 10 s is auto-denied (G-10).

## podman-live.sh -- live verification pass after the Podman switch (N-8), fully automatic

**Run:** `tests/manual/podman-live.sh [--display]`.

**Changes your environment:** nothing of the working sandboxes (N-6, M-20): it creates a throwaway
headless sandbox `t<random>n` in a temporary directory (fresh volumes, refuses if they exist or hold
agent logins; a free noVNC port) and removes it at the end (also on Ctrl-C). It rebuilds the shared
images (cached; running containers keep theirs, the next `up` of a sandbox uses the new ones). It
does not run `./install.sh` or `stop-host` (they stop the gate daemons of all sandboxes): it refuses
if `~/.agnt-snbx` differs from `host/`, and step 11 stops only its own gate unit. The engine-wide
task container (M-15, used by the host agent) is only checked if it runs; if not, it is started,
checked and stopped. **No gate request is approved** (only the auto-denied `sudo` of `check`).

**Who runs it:** anyone, an agent too (an ordinary test, N-6). Each command line shows its time,
each step its total.

**Needs:** the images buildable (internet), `~/.agnt-snbx` up to date (`./install.sh`). `--display`:
a Weston window of the test sandbox opens (run it at the desk); other sandboxes in `display` keep theirs. No
questions are asked; logs of every command go to `$TMPDIR/agnt-snbx-n8-<date>/` (default `/tmp`).

| Step | Requirements (what) |
|---|---|
| 1 `up` | N-4 (root reference rebuilt), T-8 (two images), L-5 (lifecycle via `sandbox.sh`), T-9 (prints the cached rebuild time) |
| 2 `check` | N-3 (checks inside dev), S-2 (caps, no engine socket), S-6/S-9 (netguard rules, DNS), N-4 (root reference), G-8 (gate dir = daemon dir) |
| 3 `task up`, `task check` (only `task check` if the task container runs) | P-6 (task container), T-8 (base image without graphics) |
| 4 limits and mounts | S-4 (`pids.max`, `oom_score_adj`), G-8 (requests rw / answers ro, nosuid, nodev) |
| 5 identity and tools | D-6 (git identity = host user, only name/email), O-1 (OpenCode version = pin), L-4 (`/work/trees`, `/work/main`) |
| 6 round trip with a temporary repo | X-2 (git transport), X-9 (`init`, `fetch`), D-6 (agent commit author), L-4 (`/work/main` after `init`) |
| 7 put/pull files | X-11 (owner dev, setuid stripped, symlink skipped, no overwrite without `--force`, bad name), X-6 (pull without symlinks/setuid, `..` and absolute paths rejected) |
| 8 freeze/thaw | G-13 (manual pause), N-2 (subcommands) |
| 9 recreate | D-3 (`/work` survives, changes outside volumes do not), D-4 (`/home/dev` survives), M-12 (`down` leaves the Weston of other sandboxes in `display`, if any run) |
| 10 stopped dev | L-5 (`up` after a relogin removes stopped containers first) |
| 11 own gate unit stopped, up, check | H-2 (`up` starts the host unit again); `stop-host` itself is not run (all sandboxes) |
| 12 `--display` | A-3 (sound restrictions in `check`), P-* (Weston), M-12 (`down` stops its own Weston) |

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
