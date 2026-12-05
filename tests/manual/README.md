# Manual tests (N-6)

Tests that need a human: a click in a host window, a look at the screen, a password, or a
change of the user's home (`~/.agnt-snbx`, `~/.claude`). Everything else is automated in the
script; the human only does what the script asks and answers its questions. Each script
prints `PASS`/`FAIL` per check and `Result: N passed, M failed` at the end (exit code 0 only
if nothing failed). Run from anywhere; the scripts `cd` to the repo themselves.

Offline tests without a human are in `tests/` (`python3 -I tests/test-*.py`).

## gate-console.sh -- sudo gate decisions from the console and the window (G-15..G-17)

**Changes your environment:** runs `./install.sh` (copies `host/` to `~/.agnt-snbx`) and
`./sandbox.sh up` with the profile from `.env` (restarts the gate daemon if its mode changed).

**Needs:** a graphical session (the window), the sandbox images built.

**Steps** (the script sends three `sudo` requests from `agnt-snbx-dev`, each with
`SUDO_GATE_REASON`, and says what to do):

| Step | You do | The script checks |
|---|---|---|
| 0 | nothing | the gate daemon runs with `GATE_UI` (new code) |
| A | ignore the window; answer `y` in the terminal; then confirm the window closed | container gets `id -u` = 0; window closed by itself (your answer) |
| B | click **Deny** in the window | container gets the "declined root" hint; a late console `allow` is refused (first decision wins) |
| C | nothing (do not click the window) | `show --json` has the fields under `untrusted` with the reason; `deny --by live-test` reaches the container; the daemon log has `decided by live-test` |

Different commands per step (`id -u`, `id -un`, `id -g`): a repeat of a denied argv+cwd within
10 s is auto-denied (G-10).

## gate-console-only.sh -- console-only gate mode, no window (G-17)

**Changes your environment:** runs `GATE_UI=console ./sandbox.sh up` (restarts the gate daemon in
console mode; `.env` is not changed) and at the end, also on Ctrl-C, `./sandbox.sh up` to return
to the mode from `.env`.

**Needs:** the sandbox up, a second terminal, a graphical session (to see the notification).

| Step | You do | The script checks |
|---|---|---|
| 0 | nothing | the daemon runs with `GATE_UI=console` |
| A | run `./sandbox.sh gate watch` in a second terminal; answer `y` there; confirm there was no window and there was a notification | container gets `id -u` = 0; no window, notification (your answers) |
| B | press Enter in `gate watch` (default: deny) | container gets the "declined root" hint |
