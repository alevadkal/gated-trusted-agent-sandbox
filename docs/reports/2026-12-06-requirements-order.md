# Requirements order review 2026-12-06

Review of the open rows of `docs/requirements/` for dependencies (`After:`), so that
`tools/req-status.py` puts the rows that enable or protect other work first. Read-only on code;
only `After:` fields were changed, no meaning, status or `Left:` text. Base: master at d3b71fb.
`req-status.py --check`: 145 requirements, 73 open, 0 problems; `tests/test-req-status.py` OK.

## Do first (recommended order)

1. M-12 (several sandboxes up at once): `down` of any sandbox stops the shared Weston/pulse (C2);
   every throwaway test sandbox that goes down closes the working display sandbox's window.
2. M-6 (sandbox registry): `rm` drops the registry entry even when removal failed (C3); test
   sandboxes are created and removed all the time, leftovers then vanish from `list`.
3. M-20 (disposable `test` sandbox for gate tests): today `tests/manual/gate-console.sh` approves
   requests in the working sandbox and runs `./install.sh`; blocks G-2, G-6, G-7, N-3, N-9.
4. X-8 (review list for accepted code) with M-22 S4: file names `--repo`/`--rev` in an agent
   branch switch off the hidden-character check of `fetch`; affects every fetch now.
5. M-2 (engine install copies the whole engine): `~/.local/bin/agnt-snbx` links into the engine
   repo, so a branch checkout changes the host CLI at once (C6); blocks M-3, M-17, M-19.
6. N-11 (requirement coverage by tests): 100+ rows `MISSING`; without tags nobody can tell
   which `[x]` rows a change breaks.
7. M-21 (rename environment -> recipe, split `sandbox.sh`): must land before M-10 creates the
   directory, or `environments/` is created and renamed again; blocks M-4, M-7, M-1.
8. M-8 (image contract document + `check`): blocks M-10 (image build layout), M-11 (harness
   adapters), M-9 (no distro code in the engine).
9. N-8 (live pass: non-cached rebuild and `--display` run): blocks A-3, G-4, O-1, T-9, N-3.
10. D-7 (safe command for delegating to the inner agent): blocks D-8, N-10, V-3.

`req-status.py` sorts ready rows alphabetically, so this order is a recommendation; the tool
guarantees only that the dependent rows come after these.

## After: changes

Added or changed:
- M-20 (test sandbox): `M-13, M-12` -> `M-12, M-6`. M-13 is done; M-6 because the test removes
  its sandbox with `rm` (C3).
- G-2 (decision data, live look in the console): `G-11` (done) -> `M-20`: the live gate run
  belongs in the test sandbox.
- G-6 (waiting: live allow/timeout/deny sequence): `G-9` (done) -> `M-20`: it approves requests.
- N-3 (`check` as dev; gate-console log, display clauses): added `N-8, M-20`.
- G-4 (gate files root-owned, live N-4 on the rebuilt image): `N-4` (done) -> `N-8` (the
  non-cached rebuild is N-8's open part).
- O-1 (OpenCode in the image): added `N-8` (its non-cached build is the N-8 rebuild).
- M-3 (engine developed in a sandbox): added `M-2` (its `Left:` says it needs M-2).
- M-4 (sandbox directory): `M-5` (done) -> `M-21, M-10` (what is left is the `RECIPE` key).
- M-7 (git-style CLI): `M-4, M-6` -> `M-4` (left: the recipe column of `list`, needs the key).
- M-10 (image build layout): added `M-21` (recipe rename first).
- M-1 (terms): added `M-21` (the rename changes the terms).
- M-17 (rows to rewrite): `M-16` (done) -> `M-2, M-10, M-11` (the steps its rows wait for).
- M-19 (tests): added `M-2, M-11` (its `Left:` is their offline tests).
- O-8 (OpenCode drafts its requirements): `M-12, D-7` -> `M-12, D-10`. The user gives OpenCode
  its task directly, not through D-7 delegation; the third-party-provider warning (D-10) must
  reach the OpenCode session first.

Removed (done, or the open part does not depend on it):
- G-5 (gate request, offline test) `G-3`; X-9 (`init`/`reset` live) `X-2`; M-12 `M-5, M-13`:
  all done.
- M-21 `M-4`: step 4 landed; the remaining M-4 part now waits for M-21 (would be a cycle).
- D-1 (sudoers checks), G-1 (plugin checks), S-12 (credential checks): `N-8`. Their `Left:` is
  adding checks to `check`; N-8's open part (non-cached rebuild, display run) does not enable it.
- S-1 (`shell` as dev, recorded): `N-8`; the interactive `shell` run is N-2's open part, not N-8's.
- S-13 (token scan in `check`): `S-12`; sibling checks, can be done in either order.
- M-14 (isolation between sandboxes): `M-12`; M-12's open part is the display units only.
- M-18 (host agent hooks): `M-7`; what is left is the user's own `ask` rule.

## Stale or contradicting rows (not edited)

- M-12 `Left:` still lists C7 (`up` writes before validating) and M-14 `Left:` lists C4 (quoted
  port), both marked fixed in M-22 and M-4.
- M-4 "Fixed" text names `GATE_UI` among the checked keys; G-17 removed the key.
- M-5 (C12): `AGNT_SNBX_NAME` override and "until M-4" are stale; M-1 still says `GAME_REPO`.
- M-17 lists G-11, G-16, G-17 etc. as to rewrite; they were rewritten on 2026-12-06.
- H-1 lists `python313-tk` as a dependency; the Tk window is gone (G-11).
- P-6: its own `Left:` says the row text names non-existent `TASK_MEM_LIMIT`/`TASK_CPUS`.
- M-20 vs G-18 vs N-6: G-18 (2026-12-06) says a gate test without model calls is an ordinary
  test anyone may run; N-6 and AGENTS_BRIEF.md still require a per-commit user approval for an
  agent; M-20's reason ("the per-commit review stays for tests that touch a working sandbox")
  predates G-18. The user should state which rule holds.
- X-6: `Left:` is followed by a long "Fixed ..." text with no `After:`, so the index shows the
  whole history as "what is left".

## What degrades work right now

- `tests/manual/gate-console.sh` runs `./install.sh` (stops the gate units of all sandboxes,
  `agnt-snbx-*-sudo-gate`) and approves requests in the working sandbox (M-20 not done). A gate
  unit that is stopped leaves the other sandboxes' `sudo` waiting until the 1800 s timeout.
- `tests/manual/podman-live.sh` step 11 runs `stop-host` on the working sandbox, which stops
  every sandbox's gate unit (M-12 design) and the display units.
- No row says that a test must not stop other sandboxes' gate daemons or run `install.sh`;
  M-20 as written does not cover it. Open question: how a test sandbox runs gate daemon code
  under test without `install.sh` replacing `~/.agnt-snbx` for all sandboxes (M-2).
- `fetch` hidden-character check can be switched off by file names (M-22 S4, X-8).
- `agnt-snbx` link into the engine repo (M-2, C6): checking out an agent branch for review
  changes the CLI that manages all sandboxes.
- `down` of a headless sandbox closes the display sandbox's window (M-12, C2).
- Coverage gaps (N-11): changes cannot be checked against most `[x]` rows.
