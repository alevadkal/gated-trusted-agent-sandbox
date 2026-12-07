# Manual tests (N-6)

Tests that need a human: a look at the screen, a password, or a
change of the user's home (`~/.agnt-snbx`, `~/.claude`). Everything else is automated in the
script; the human only does what the script asks and answers its questions. Each script
prints `PASS`/`FAIL` per check and `Result: N passed, M failed` at the end (exit code 0 only
if nothing failed). Run from anywhere; the scripts `cd` to the repo themselves.

Offline tests without a human are in `tests/` (`python3 -I tests/test-*.py`).

## podman-live.sh -- live verification pass after the Podman switch (N-8), fully automatic

**Run:** `tests/manual/podman-live.sh [--display]`.

**Changes your environment:** nothing of the working sandboxes (N-6, M-20): it creates a throwaway
headless sandbox `t<random>n` in a temporary directory (fresh volumes, refuses if they exist or hold
agent logins) and removes it at the end (also on Ctrl-C). It builds the images
of the repo engine (`agnt-snbx-*:repo`, cached); the working sandboxes' `:latest` images stay (M-2). It
does not run `./install.sh` or `stop-host` (they stop the host units of all sandboxes): it runs
the repo's `./sandbox.sh` (the engine under test, M-2). The engine-wide
task container (M-15, used by the host agent) is only checked if it runs; if not, it is started,
checked and stopped. There is no root command (G-0d): step 8 checks that `root` and `task root` are refused.

**Who runs it:** anyone, an agent too (an ordinary test, N-6). Each command line shows its time,
each step its total.

**Needs:** the images buildable (internet). `--display`:
a Weston window of the test sandbox opens (run it at the desk); other sandboxes in `display` keep theirs. No
questions are asked; logs of every command go to `$TMPDIR/agnt-snbx-n8-<date>/` (default `/tmp`).

| Step | Requirements (what) |
|---|---|
| 1 `up` | N-4 (root reference rebuilt), T-8 (two images), L-5 (lifecycle via `sandbox.sh`), T-9 (prints the cached rebuild time) |
| 2 `check` | N-3 (checks inside dev), S-2 (caps, no engine socket), S-6/S-9 (netguard rules, DNS), N-4 (root reference) |
| 3 `task up`, `task check` (only `task check` if the task container runs) | P-6 (task container), T-8 (base image without graphics) |
| 4 limits and mounts | S-4 (`pids.max`, `oom_score_adj`), G-0b (no gate dir or gate-off mount) |
| 5 identity and tools | D-6 (git identity = host user, only name/email), O-1 (OpenCode version = pin), L-4 (`/work/trees`, `/work/main`) |
| 6 round trip with a temporary repo | X-2 (git transport), X-9 (`init`, `fetch`), D-6 (agent commit author), L-4 (`/work/main` after `init`) |
| 7 put/pull files | X-11 (owner dev, setuid stripped, symlink skipped, no overwrite without `--force`, bad name), X-6 (pull without symlinks/setuid, `..` and absolute paths rejected) |
| 8 no root command, freeze/thaw | G-0d (`root` and `task root` refused with any arguments, nothing runs in dev; refused while frozen), G-0b (`up`/`check` report frozen, `up` keeps the pause), G-13 (manual pause), N-2 (subcommands) |
| 9 recreate (a `/var/tmp` marker written as dev) | D-3 (`/work` survives, changes outside volumes do not), D-4 (`/home/dev` survives), M-12 (`down` leaves the Weston of other sandboxes in `display`, if any run) |
| 10 stopped dev | L-5 (`up` after a relogin removes stopped containers first) |
| 11 final check | G-0b (no gate unit), N-3 |
| 12 `--display` | A-3 (sound restrictions in `check`), P-* (Weston), M-12 (`down` stops its own Weston) |

Not covered (stay `[~]` with their own `Left:`): G-1 extra plugin checks,
D-1 `sudo -l` view, S-12 extra credential checks, S-1 interactive `shell`.

## multi-sandbox.sh -- several sandboxes at once (M-12, M-14, M-19), fully automatic

**Run:** `tests/manual/multi-sandbox.sh` (no arguments; other sandboxes such as `ourgame` may stay up).

**Changes your environment:** creates two throwaway sandboxes `t<random>a`/`t<random>b` in a temporary
directory, starts them in `headless`, starts a listener on 8000 in one, runs `check` in
both (the other sees it closed), then `rm` of both (containers, volumes, network, registry
entries). An agent may run it like the N-8 run.

| Step | Requirements (what) |
|---|---|
| 1 `new`, `up` x2 | M-4 (sandbox directory), M-12 (two at once) |
| 2 names and labels | M-5 (derived names, `agnt-snbx.sandbox` label), G-0b (no gate daemon) |
| 3 `check` x2 | M-14 (other sandbox's listener on 8000 closed, the probe asserted; mounts of this sandbox only) |
| 5 `list`, `rm` | M-6 (`rm` removes everything but the directory), M-7 (`list`) |
