# Reviews 2026-12-06: security (threat model) and cold review of steps 3-5

Two independent read-only reviews (Claude Opus, cold: code and requirements, no conclusions of
the implementer) of commits e4c4a20..2b24474 (named sandboxes, sandbox directories, registry,
`agnt-snbx` CLI, parallel headless). Findings are tracked in M-22 (sandboxes.md) and in the rows
named below. "Verified" = re-read in the code by the implementer after the review.
OpenCode was asked for its own review separately by the user (O-8); its result is not merged here.

## Security review (S = security finding)

| # | Severity | Finding | Rows | State |
|---|---|---|---|---|
| S1 | high | `pull-files` (X-6) has no exclude list and keeps exec bits: a pulled `main` brings `.git/config` (`core.fsmonitor`), `.claude/`, `.envrc`, `.vscode/`, `agnt-snbx.conf`; a git-aware prompt in `sandbox-out/main` runs agent code on the host. `sandbox-task pull` (X-14) is protected, `pull-files` is not. | X-6, X-14 | verified; **fixed** 2026-12-06 (cold review of the fix found a bare-repository bypass: `HEAD` excluded too, see X-6) |
| S2 | high | `agnt-snbx.conf` is `source`d by bash and found by walk-up; an unknown NAME is registered without asking. A conf in a merged agent branch or a cloned repo (`X=$(cmd)`) runs on the host when the user runs `agnt-snbx fetch` inside `REPO`; the M-4 "not inside REPO" check runs after the `source`, with the attacker's `REPO`. Found by both reviews. | M-4, M-6, M-7 | verified; **fixed** 2026-12-06 |
| S3 | medium | Gate window: Tab moves focus to Allow, Space presses it (Tk defaults); the window is topmost and appears while the user types. | G-11 | verified; focus under xfwm4 to check live; decided 2026-12-06: window removed, console with a confirmation code (G-11, G-19); **fixed** 2026-12-06 (window code removed; live run of the new console pending) |
| S4 | medium/low | `tools/check-text.py` parses options anywhere: files named `--repo` and `--rev` in an agent branch switch the hidden-character check of `fetch` off (reproduced in a scratch repo). A NUL byte in the first 8 KB marks a file "binary" and skips it. | X-7/N-5 (`fetch` text check) | verified; **fixed** 2026-12-06 (X-8) |
| S5 | low/medium | The `fetch` review list (X-8) lacks `.claude/`, `.mcp.json`, `CLAUDE.md`/`CLAUDE.local.md`, `agnt-snbx.conf`, `.github/workflows`. | X-8 | verified; **fixed** 2026-12-06 (X-8) |
| S6 | low | Container-controlled text reaches the host terminal raw: commit subjects in `fetch`, file names in `check-root.sh`/`check-sandbox.sh` output (ESC/OSC sequences). | X-5, N-3, N-4 | plausible; **fixed** 2026-12-06 (X-8) |
| S7 | low | `sandbox-task` PULL_EXCLUDE lacks `agnt-snbx.conf`, `CLAUDE.local.md`, `GEMINI.md`, `.cursor*`, `.github`. | X-14 | verified; **fixed** 2026-12-06 |
| S8 | low | `up PROFILE` writes the value into the conf before validating it: `up '$(cmd)'` persists and runs on every later `source`. | L-5 | verified; **fixed** 2026-12-06 |
| S9 | low | Gate denylist misses root shells present in the image: `sudo tmux`; also `rsync -e`, `ssh -o ProxyCommand`, `gcc -wrapper`, `rpm --eval`, `tar --to-command`. | G-6 | plausible (list accepted as incomplete) |
| S10 | medium | dev owns port 6080 in its netns: it can replace noVNC with its own page; opened in the user's browser at `127.0.0.1:PORT` the page can reach other sandboxes' noVNC (no Origin check) and host loopback services. | S-5, M-14 | plausible, to check live |
| S11 | low | `HOST_IPS` is a snapshot at `up`: host addresses added later (VPN, public IPv4) are reachable until the next `up` (`check` would catch it). | S-6 | plausible |

Checked and found sound by the security review: gate daemon file handling (lstat, `O_NOFOLLOW`,
owner, nonce = file name, `answers` ro, first decision wins, answer before unpause, console
`clean()`); sudo plugin (realpath, root-owned ancestors, `env_reset`, option rejection, in-memory
argv); isolation between sandboxes (own gate directory, mounts, network, netguard; podman subnets
dropped; dev without NET_ADMIN; name validation in both places; takeover of a registered NAME
refused); exchange (`ext::` only via `-c`, no submodules, pinned remote, `host/*` excluded, branch
name check, `pull-files` path check, `sandbox-task pull` symlink checks); hooks (task-hook quoting,
explicit ask, docker/sudo matching; edit-scope-hook containment).

## Cold review of steps 3-5 (C = conformance finding)

| # | Finding | Rows | State |
|---|---|---|---|
| C1 | = S2 (walk-up + `source`). | M-4, M-7 | verified; **fixed** 2026-12-06 |
| C2 | `down` of any sandbox stops the shared Weston and pulse: a headless sandbox's `down` closes the display sandbox's window. | M-12 | verified; **fixed** 2026-12-06 (only `down` in `display` stops them) |
| C3 | `rm` without a name skips `check_reg`: in a copied directory it deletes the original sandbox's volumes. Errors of podman/systemctl are swallowed but the registry entry is always removed (leftovers vanish from `list`, `--uninstall` passes). | M-6 | verified; `rm` without a name **fixed** 2026-12-06 |
| C4 | The conf is read three ways (bash `source`, `sed`, compose `--env-file`): `REPO` with a space runs a command, `new --repo '/x/R&D'` writes a broken line (sed `&`), a quoted `VNC_WEB_PORT="6081"` makes the M-14 probe use port `"6081"` and always pass. | M-4, M-14 | verified (`&`); **fixed** 2026-12-06 |
| C5 | multi-sandbox.sh does not assert that the other sandbox's netguard address was probed (empty `OTHER_IPS` passes); port 6080 listens only in headless; no positive control that a probed port is open from the host. | M-14, M-19 | plausible |
| C6 | M-3/X-10 cite `tests/test-sandbox-dir.py` for the engine-`REPO` `fetch` warning, which it does not test; the warning compares only with this engine path. `~/.local/bin/agnt-snbx` links into the engine repo, which is a sandbox's `REPO`: checking out an agent branch for review changes the host CLI at once (M-2 not done). | M-3, X-10, M-2, H-3 | verified |
| C7 | `up` writes `PROFILE` and `compose.vars` before validating profile and port; `[[ $PROFILE == display ]]` is unbound under `set -u` without a `PROFILE` line. | L-5, M-12 | verified; **fixed** 2026-12-06 |
| C8 | Refusals that do not say what to do: `./install.sh`, `./sandbox.sh up` hints from a sandbox directory, `compose.yaml` "run via ./sandbox.sh up"; the re-point prompt dies silently at EOF; the copied-directory refusal does not list state and volumes. | M-6 | verified |
| C9 | `agnt-snbx -C DIR up` (git order) walks up from `.` first (may register/re-point), then prints usage. | M-7 | verified; **fixed** 2026-12-06 |
| C10 | Failed `new` leaves created parent directories, removes a pre-existing empty one; does not warn about leftover `agnt-snbx-NAME-*` volumes (a lost registry entry -> silent inheritance of agent logins). | M-4, M-6 | verified |
| C11 | Tests: multi-sandbox.sh greps ` FAIL` with colour codes; `free_port` may return the same port twice; test-sandbox-dir.py "dev before netguard" passes when the call is missing (`find` = -1); no offline test of `write_vars`, `-C` with spaces, VS Code profile removal. | M-19 | verified |
| C12 | Stale docs: sandboxes.md header "nothing implemented yet"; M-4 key list (`VNC_PORT`, `GATE_UI`, `ENVIRONMENT`); M-5 `AGNT_SNBX_NAME` override and "until M-4"; M-1 `GAME_REPO`; README noVNC port 6080 only; X-12/README exclusion list without `agnt-snbx.conf`/`compose.vars`; L-5 "only `up display`"; G-17 `[x]` rests on the frozen gate-console-only.sh run. | M-1, M-4, M-5, X-12, L-5, G-17 | verified |

Checked and found correct (apart from the above): M-5, M-6 core flows, M-7 walk-up and `-C`,
M-12 port refusal, M-13, M-14 mount check, M-15, M-16, L-1, H-2, H-3, H-5, per-sandbox names in
G-8/G-10/G-13/G-16, X-6 output directory, D-7 wording; podman-live.sh and gate-console.sh ports.

## Cold review of the first M-22 fixes (de0cdad, 2026-12-06)

Claude Opus, read-only. Conf parser and walk-up found sound (no `source`/`eval`/sed on the conf, fixed key list for `printf -v`, keys unset before reading, values never printed; a planted conf found by walk-up causes no action, also when symlinked to the real conf). Findings, all fixed in the next commit: high - a bare-repository layout under any name bypassed the `pull-files`/`sandbox-task pull` exclusions (`HEAD` now excluded; the reviewer's `git status` + `core.fsmonitor` run was not reproduced by the implementer, but git does take the directory for a repository and read its config); low - trailing `/` in `pull-files`, `--task` with a symlinked `sandbox-out`, missing agent config directories (`.gemini`, ...), list parsed differently in bash and Python (blanks, CR), `GATE_UI` from the environment unchecked before `compose.vars`, a broken conf of another sandbox dropped its port from the M-14 check (now also the running netguard's published port), `set_conf` lost the file mode, no hint about quotes (`ALLOW_HOST`), `PIDS_LIMIT=0` (= no limit) accepted, `-C ''` fell back to walk-up; doc overclaims (S1 fixed, M-22 git work tree wording, X-12 list).

## Cold review of the console-only gate (df8b6c6, 2026-12-06)

Claude Opus, read-only. No way found for the container agent to get an allow without the code or to learn it (random code in host-only `pending/`, checked by the daemon with `compare_digest`, bound to sandbox and nonce). Findings: medium - container text could fake console lines by space padding (fixed: `[N spaces]`, 60-character continuation lines with ` | `); medium - G-19 overclaimed "no decision without reading the request in the console": `gate show` prints the code to any host program, the H-5 ask hook is the real barrier (row corrected); low - `watch` exited when a request vanished (fixed), late decision reported as sent (fixed), SIGTERM left `pending/` (fixed), one request at a time in `watch --all`, `--by` position, old-daemon restart only by `GATE_UI` (accepted, G-19 row); test gaps (code not derived from the request, races) closed by new offline tests.

## Cold review of the throwaway test sandboxes (7580aad, 2026-12-06)

Claude Opus, read-only. The deleted `gate-console-only.sh` leaves no gap. Findings:

| ID | Finding | Status |
|---|---|---|
| T1 | Cleanup of `podman-live.sh`/`gate-console.sh` (and `multi-sandbox.sh`) ran `rm NAME` whenever the registry entry existed, also for a leftover sandbox of the same random name the run did not create: its volumes and agent logins would go. | **fixed**: `rm` only after this run's `new` succeeded; a registered name is refused at the start |
| T2 | Ctrl-C in `podman-live.sh` kills `tee`, the first `echo` of cleanup dies of SIGPIPE before `rm`. | **fixed**: `trap '' PIPE`, `rm` before any output |
| T3 | `up display` then `up headless` (or `rm`) leaves Weston running; with the C2 fix no later `down` stops it. | goes away with one Weston/pulse per sandbox (user 2026-12-06, M-12) |
| T4 | `podman-live.sh --display` checks Weston only at the start; Ctrl-C between `up display` and `down` leaves it. | goes away with one Weston/pulse per sandbox |
| T5 | `gate-console.sh` step D fed the code to `watch --all` even when other requests were pending: an agent's request shown first would get a deny decided by the test (G-18). | **fixed**: step D skipped (own request denied) when others are pending |
| T6 | Weak checks: "no code in notifications" passed with no codes recorded; `-ge 4` vs "expected 4"; a task container started by the test stayed up on Ctrl-C. | **fixed** |
| T7 | H-2, README and M-22 still describe `down` and C2 the old way; N-6 does not say the shared images are rebuilt. | N-6 fixed; the rest rewritten with the per-sandbox display step |

## Cold review of the safe fetch (a6d6094, 2026-12-06)

Claude Opus, read-only, reproduced in scratch repos. Fixed: `T` changes unchecked; a symlinked
directory hid `.claude`/`.vscode`/`.github`/`.githooks` from the review list; merge base from HEAD
(detached HEAD or a branch made from the agent's ref hid everything); raw branch names in the
`fetch` output; review list shorter than `host/task/pull-exclude` (embedded repository `HEAD`,
`*/.envrc`, `GEMINI.md`, `.cursor*`, `*.mk`, ...); an internal error looked like findings; no size
cap. Accepted: case-sensitive matching (Linux). Details in X-8.
