# Docs review 2026-12-07 (user view and developer view)

Two read-only agents in the engine sandbox, run after G-0 (no sudo, no modes):
`review-user` (sonnet: README, usage text, `sandbox-task help`) and `review-dev`
(opus: AGENTS_BRIEF, CLAUDE.md, container/agents/AGENTS.md, docs/architecture.md,
docs/requirements/). Answers read through the host reader subagent; findings below are
the agents' claims unless marked "checked" (host) or "wrong" (host). Nothing fixed yet:
decisions and fixes go into the rows (requirements first).

## User view (U)

High:
- U1 `agnt-snbx help` / `--help` is not a command: outside a sandbox dir it fails with
  "no agnt-snbx.conf". Checked (no help case in sandbox.sh).
- U2 README "First run" omits clone + cd and that install.sh starts the watcher unit
  (`up`/`task up` refuse without it; needs a systemd user session).
- U3 README "Nothing is installed into the host system" while install.sh adds deny entries
  and the watcher unit; the list there is incomplete. Checked (the unit is not named).
- U4 `agnt-snbx.conf` keys are not explained; `DNS_SERVER` defaults to a home-router
  address (sandbox.sh), `RENDER_GID` is host-specific; `ALLOW_HOST`, `CLAUDE_AUTH` unexplained.
- U5 README step 3 says `fetch` prints the branch list; it prints counts and warnings, the
  list goes to the report file. Checked.

Medium:
- U6 README uses `host/master`; agent claims the main branch is `main`. Wrong (it is master).
- U7 usage text and README command table differ (`fetch --print`, `auth-watch status`,
  `task freeze|thaw`, `pull-files --task`, `agent run` and opencode, TOPIC charset).
- U8 First run omits `agnt-snbx task up` though the task scenario needs it.
- U9 troubleshooting sends a `check` deviation to `reset --all` (wipes /work and logins);
  an image deviation needs a rebuild instead.
- U10 troubleshooting "container stayed paused -> thaw" is gate-era wording; now: frozen.
- U11 gate wording left: "No sudo gate" phrasing, repo name "gated-...", N-3, M-4 (MODE,
  GATE_DIR keys).
- U12 order: Claude Code settings (hooks, ask rules) and Security rules come late.
- U13 the ask-rule sentence mixes rules, hook, G-0b and Docker; no literal settings snippet.
- U14 First run assumes openSUSE (zypper) silently; installs docker-compose; no versions.

Low:
- U15 `sandbox-task help`: "By default also no ... root" implies a removed switch.
- U16 `sandbox-task help` names the repo hook path, not the installed copy; "edit-auto
  modes" can be confused with the removed sandbox modes.
- U17 README pull-exclude list is partial; point to `host/task/pull-exclude`.
- U18 requirement IDs in user text without a hint where to look them up.
- U19 Uninstall `podman rmi` misses the `:repo` tags.
- U20 `init` without REPO / which branch is pushed: not said.
- U21 manual tmux start vs `agent run`: when to use which.
- U22 "log in once" does not say the login is shared (D-13b) or how OpenCode logs in.
- Side note: the running sandbox image still has the gate text in its managed CLAUDE.md:
  images predate G-0 (rebuilt by `./install.sh` + `up`, D-13d); README does not tell
  existing users to rebuild after an update.

## Developer view (D)

High:
- D1 checks.md N-4 [x] describes sudoers/PAM/gate-plugin hash checks (G-0a removed them).
- D2 boundary.md S-3 [x] (a) still lists gate mounts and compose.strict/normal; not in G-0c.
- D3 sudo-gate.md G-2, G-4, G-12, G-14 still [x] in superseded sections.
- D4 CLAUDE.md says "*.md: UTF-8" while N-5 and tools/check-text.py say printable ASCII
  for every text file. Checked.
- D5 sandboxes.md M-8 [ ] requires sudo >= 1.9 with plugins; M-9, M-11 mention the gate.
- D6 checks.md N-2, N-2b describe interactive `root`; the command list misses
  `root -- CMD`, `task root`, `task freeze|thaw`, `new|list|rm`, `auth-watch status`.
- D7 history.md has no 2026-12-07 entries (G-0, N-14 [-], N-15, N-16, D-13); the
  2026-12-06 "two modes" entry reads as current.

Medium:
- D8 architecture diagram omits the shared login store and the watcher (freeze arrow);
  "every sandbox has its own copy of everything" is no longer true.
- D9 architecture: only Xvfb shown; Weston on the GPU, `task root`, `task freeze/thaw` missing.
- D10 tools/check-text.py HOST_CODE lists container/sudo/*, lacks container/no-sudo etc.
- D11 G-0 `Left:` and the index still list task freeze/thaw (done).
- D12 G-13, D-1, D-2, L-6 keep [x] with "Changed by G-0" notes against "a changed row
  loses its mark until re-verified".
- D13 host-package.md H-1, H-2 describe the gate unit; H-2 lacks the watcher unit; H-5
  cites `task up --allow-root` (gone).
- D14 M-18 lists an ask rule for `--allow-root`; M-18b (user ask rule for `root`) vs G-0b
  (the hook is the ask rule).
- D15 `-C DIR`: M-7 says after the subcommand, G-0b says global before it.
- D16 N-3b asks for a gate-console log (script gone); N-3 still has the strict-mode step.
- D17 N-6, N-8, N-9, M-20 describe removed gate tests and scripts.
- D18 the status legend (requirements README, AGENTS_BRIEF) lacks [-].
- D19 deferral rule twice: "deferred to open.md" (AGENTS_BRIEF, N-7) vs [-] with
  `Deferred:` (N-14).
- D20 N-15: "whoever maintains the requirements" not named; "test-only change needs one
  author" vs N-11 (new test must fail first); AGENTS_BRIEF still prescribes a host test
  workflow (sandbox-task); row-style text duplicated.
- D21 AGENTS_BRIEF says `sandbox-task put` + `run` need no prompts; README section 0 says
  otherwise (X-13).
- D22 requirements README "Channels, not the inside" lists gate requests and says `check`
  inside is informational because root inside can fake it.
- D23 X-15b `Left:` asks about `--allow-root` (G-0b did `task root -- CMD`); X-17 and
  open.md mention sudo/normal mode.
- D24 [x] rows with gate text and no note: D-5, L-1, L-5, M-12, M-14, P-6, O-2, S-15, audio.md.
- D25 = U side note (images predate G-0); add the rebuild to G-0b `Left:`.
- D26 container/agents/AGENTS.md implies zypper without root; "copy of the game repo" is
  wrong for engine sandboxes.
- D27 P-5, P-6 mention noVNC (removed, S-14).
- D28 S-6 [x] omits 0.0.0.0/8, 192.0.0.0/24, 198.18.0.0/15 blocked by rules.sh.

Low:
- D29 M-19d is [~]; L-5b, M-17b, open.md carry gate text without a superseded mark.
- D30 AGENTS_BRIEF: an OpenCode commit prefix vs the trailer rule; a session-specific
  "user allowed git commit"; requirements README header "v0.6.2-draft ... preliminary";
  the repo name.

## Open questions (agents)
- `agnt-snbx help` as a real command? (U1)
- keep "gated" in the repo name? (U11, D30)
- who maintains the requirements (N-15)? (D20)
- M-18b still wanted? (D14)
- `-C DIR` position? (D15)
- [x] with "Changed by G-0" before the G-0b live check? (D12)
