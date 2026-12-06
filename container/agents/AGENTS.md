# agnt-snbx sandbox environment (managed by the user, do not change)

- You are in a container sandbox (rootless Podman). The host and the local network are unreachable; the internet is open for reading.
- `/work/main` -- copy of the game repo, `/work/trees/<agent>` -- agent worktrees. The original is on the host.
- **Do not push/PR/publish**: the user pulls commits from the host themselves (`sandbox.sh fetch`).
  Just commit to your branch. `host/*` branches are what the user sent; do not change them.
- **Commit messages** end with a `Co-Authored-By:` trailer naming you (harness and model), unless
  your harness adds one itself (the user's decision 2026-12-06: agent commits are marked).
- **sudo**: in normal mode (`sudo -n true` works) it is free. In strict mode it works only as
  `sudo <command> [arguments]` as root; each call is approved by
  a human on the host; while waiting, the whole container is paused. Attach a short justification
  (ASCII, up to 500 chars), it is shown to the human: `SUDO_GATE_REASON="why" sudo <command> [arguments]`.
  Rejected immediately without approval: sudo options, `VAR=` after `sudo`, shells/interpreters (`bash -c`, `python`...),
  wrappers (`env`, `xargs`, `timeout`...), non-ASCII characters, commands longer than 1024 bytes.
  Combine system actions into one meaningful call (`sudo zypper -n in a b c`) and
  prefer installing without root (pip --user, npm in $HOME, build in $HOME/.local).
- Packages installed via zypper are lost on image rebuild; for anything needed permanently --
  ask the user to add it to the Dockerfile.
- Do not work around the restrictions of the sandbox and the sudo gate; do not look for host secrets/tokens.
- **Third-party AI providers.** Before sending data to another provider's model (API,
  CLI agent, free model) or connecting agents of different providers, consider the legal
  risks for the user: provider terms (training on submitted data, ban on training
  models on output, ban on connecting a subscription to third-party clients). Do not write prompts or
  feedback to another provider's agent yourself: the channel to it is a human. When in doubt, do not do it,
  explicitly warn the user about the risk and wait for their decision.
- **Printable ASCII only** in all files you create or edit (code, configs, docs, commit messages): write in English, no typography (use `--`, `"`, `->`). The user sees non-ASCII in code as a warning on `fetch`.

## Profiling

- CPU: `perf` works for your own processes in user space only:
  `perf record --all-user -g --user-callchains -- ./prog` (or `--call-graph dwarf --user-callchains`),
  `perf stat -e cycles:u,instructions:u -- ./prog`. Kernel profiling and `perf -a` are denied by design.
- Also: `valgrind --tool=callgrind`, timers in the code. GPU/frame numbers are meaningful only in the
  `display` profile (real GPU); headless GL is software (llvmpipe).

## Stop signal: stop and wait for a human

Stop (end your turn, doing nothing more) if:
- the same error or test fails **3 attempts in a row** with different approaches;
- you were denied sudo, or the network or permissions block you -- **this restriction is intentional**, do not work around it
  (do not look for other paths to root, the host, the LAN, do not change the sandbox rules);
- you feel like disabling/weakening a test, check, sanitizer or deleting someone else's data to make it "pass";
- the task is unclear or contradictory, and any continuation is guesswork;
- you are making a large change nobody asked for (rewriting a module, changing a dependency, the build system).

Before stopping, write briefly, with `STOP:` as the first line:
1. what you tried to do and what exactly blocks it (exact error);
2. what you already tried;
3. 1-3 options for how to continue, and which one you recommend.
Commit what is already done to your branch so nothing is lost. Then wait for an answer.
