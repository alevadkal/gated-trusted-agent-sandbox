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

## gate-console-only.sh -- console-only gate mode, no window (G-17), fully automatic

**Changes your environment:** runs `GATE_UI=console ./sandbox.sh up` (restarts the gate daemon in
console mode; `.env` is not changed) and at the end, also on Ctrl-C, `./sandbox.sh up` to return
to the mode from `.env`. **Approves its own test request** (`sudo id -u` with a test reason) via
`gate watch`: run it yourself, an agent does not decide on gate requests (G-18).

**Needs:** the sandbox up, a graphical session (D-Bus notifications). No questions are asked.

| Step | The script does | The script checks |
|---|---|---|
| 0 | `GATE_UI=console ./sandbox.sh up`; starts `dbus-monitor` for notifications | the daemon runs with `GATE_UI=console` |
| A | `printf 'y\n' \| ./sandbox.sh gate watch`; `sudo id -u` in the container | no window process while waiting; container gets 0; watch printed the reason and sent allow |
| B | the same with an empty answer (Enter); `sudo id -g` | no window process; container gets the "declined root" hint; watch sent deny |
| - | - | a `sudo-gate: request waits` notification per request; daemon log `decided by console` twice |
