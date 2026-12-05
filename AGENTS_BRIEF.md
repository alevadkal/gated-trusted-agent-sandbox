# AGENTS_BRIEF -- requirements for maintaining requirements and for agent work

This file records process agreements so that they do not get mixed with the technical
requirements in `docs/requirements/` (by subsystem, index -- `README.md`).

## Maintaining requirements

- **Source of truth** -- `docs/requirements/` (one file per subsystem). Any new/changed
  technical decision is recorded there, not only in chat/a commit.
- **Requirement implementation status** is marked explicitly in the requirements document:
  - `[x]` -- fully implemented and verified against the repository code/artifacts.
  - `[~]` -- partially implemented, or implemented but not fully verified.
  - `[ ]` -- not implemented / not verified.
  - `[!]` -- the requirement is contradictory, outdated or blocked; needs analysis.
- **When a requirement changes, its checkmark is removed** (`[x]/[~] -> [ ]` or `[~]`) until it is
  re-verified against the code. A change of wording, boundaries, threats, paths, file/service names,
  commands or verification criteria counts as a change of the requirement.
- **Verification against the code is mandatory** before setting `[x]`. A reference to a plan,
  a discussion or the agent's memory is not enough; you must state what confirms it (file/command/test).
- **External/new facts from an agent are verified** before being added to the requirements. If an agent
  brings a fact not from the repository/current document (tool behavior, CVE, config
  format, default path, API limitation, etc.), it must be verified against a
  primary source or reproduced by an experiment. Unverified facts in the requirements
  are marked `[to verify]`.
- **Hallucinations are not added to the requirements.** If verification does not confirm a fact, the
  requirements record only the verified conclusion or an open question `[to verify]`.
- **Decision history**: significant changes to requirements are reflected in the decision
  history/open questions section of the requirements document, with the date and the reason.

- **No lost requirements (N-7).** Every row that is not `[x]` has `Left:` (what is missing, or
  `deferred (open.md)`) and, if it waits for others, `After: ID, ...`. After editing requirements:
  `tools/req-status.py --write-index` (the index table is generated) and `--check` must pass.
  **Before starting a new stage**, look at `tools/req-status.py` (open rows, ready first): a stage
  is closed only when its rows are `[x]` or explicitly deferred to open.md.

## Interaction

- **Clarify what is unclear**: if a requirement, the user's intent, an acceptance criterion,
  a risk, the scope of changes or the next step is ambiguous -- the agent must ask a clarifying
  question before irreversible or significant actions. Do not silently make things up; if you have to
  make a reasonable assumption, state it explicitly.
- Answer briefly and to the point; when changing requirements/code, state what exactly was verified
  against the repository and what remains `[to verify]`.

## Working on this repo from the host (user's decision 2026-12-05)

- The host agent runs checks and experiments that do not need the host (offline tests
  `tests/test-*.py`, `tools/check-text.py`, `bash -n`, trying code) in the task container via
  `sandbox-task put` + `sandbox-task run` (X-12/X-13: no prompts for the user), not on the host.
- On the host only what really touches the host: `podman`, `systemctl --user`, `install.sh`,
  `sudo` (all of them prompt the user, H-5/H-6), and git in this repo.
- Manual tests that approve gate requests or change the user's home are run by the user (N-6).

## Third-party AI providers (D-10)

- **Third-party AI providers.** Before sending data to another provider's model (API,
  CLI agent, free model) or connecting agents of different providers, consider the legal
  risks for the user: provider terms (training on submitted data, ban on training
  models on output, ban on connecting a subscription to third-party clients). Do not write prompts or
  feedback to another provider's agent yourself: the channel to it is a human. When in doubt, do not do it,
  explicitly warn the user about the risk and wait for their decision.

## Agent commits

- For commits made by this agent, use the prefix `[Big Picle OpenCode]`.
- Before making changes, check `git status`; do not wipe uncommitted changes that are someone else's or
  unclear. If you need to safely record the state before work -- a separate temporary
  commit with an explicit mark.
- In the current session the user allowed `git commit *`; however, it is desirable to limit
  the blast radius of a commit to the relevant files only. Fine-grained restriction of a subset of
  `git commit` arguments at the tool/harness level may be unavailable -- treat
  this as a process rule, not a technical guarantee.

## OpenCode / Claude in the sandbox

- OpenCode and Claude Code are equal agents in the sandbox, unless explicitly stated otherwise.
- Requirements for OpenCode must reference the corresponding requirements for Claude Code,
  and differences (config paths, managed/policy mechanism, CLI/behavior) must be recorded explicitly.
- Any agent-specific security/restriction rules must be symmetric in meaning,
  unless there is a justified exception.
