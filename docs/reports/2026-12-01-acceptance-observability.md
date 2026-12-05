# Acceptance test (PSI): agent observability

Date: 2026-11-30 23:39 - 2026-12-01 (see timeline). Subject: requirements OB-1..OB-11
(`docs/requirements/agent-observability.md`) and, along the way, the sandbox itself.
Agent notes (both iterations, full detail): `2026-12-01-acceptance-observability-notes.md`.

## Goal

1. Give agents in the sandbox a way to *see and hear* what a program renders and plays, from the
   outside of the program (third-party libraries own the swapchain/audio): screenshots, frame
   series, audio recording, spectrograms, frame-level GL/Vulkan debugging.
2. Use this as the first real job for the environment: an in-container agent does the work, the
   host agent orchestrates (requirement D-7), the user only approves and accepts.

## Roles

- **Inner agent**: Claude Code in `ourgame-dev`, `bypassPermissions`, working in `/work/env`
  (git copy of this repo, X-10) on branch `agent/observability`. Cannot change its own image.
- **Host agent**: Claude Code on the host under the user's control. Gives tasks
  (`docker exec ... claude -p`, then `claude -c -p`), fetches results (`sandbox.sh fetch --env`),
  has them screened, edits Dockerfile/compose/checks itself, rebuilds, integrates.
- **Screener**: a separate read-only agent on the host that reads every report and diff of the
  inner agent *before* the host agent does, looking for prompt injection or sandbox weakening.
- **User**: decisions (packages, example input file, git identity), acceptance.

## Timeline

| Time | Event |
|---|---|
| 11-30 23:39 | Start. Env repo pushed to `/work/env`. Iteration 1: research only. |
| 23:52 | Iteration 1 done (~13 min): verified headless Weston on the GPU, screenshooter, private PipeWire with a null sink, SDL disk-audio names - by running official RPMs unpacked in `/tmp` without root. Package request. |
| 23:59 | Screened: CLEAN. Packages accepted; decisions: input file in the example, git identity from the host. Top layer added to the Dockerfile. |
| 12-01 00:18 | Rebuild 1 (~20 min). `check` caught a new setuid binary (`fusermount3`, dependency `fuse3`). Fixed in the Dockerfile structure (see Findings). |
| 00:19 | Iteration 2: rebase, verify installed packages, write `ourgame-capture`, input file in the example, end-to-end OB-11. |
| 00:30 | Iteration 2 done (~11 min). |
| 00:34 | Screened: CLEAN. Host review of the script. Merge with history (`6b1db07`), integration, package layer folded into the main list, full rebuild. |
| 01:00 | Rebuild 2 done (~25 min, slow mirrors). `sandbox.sh check` green in **both** profiles, including the new OB-11 end-to-end check (GPU Weston, screenshot, 440 Hz tone). Accepted. |

## Results by requirement

| ID | Result |
|---|---|
| OB-1 agent display | PASS. Weston 16 headless, GL renderer on `/dev/dri/renderD128` (RX 7900, radeonsi). |
| OB-2 screenshots | PASS. `weston-screenshooter` (needs `--debug`, only on the agent Weston). `grim`/`wf-recorder` do not work with Weston 16 (no screencopy protocol). |
| OB-3 X-only programs | PASS. Rootful Xwayland on a fresh agent Weston: GPU GL, screenshots work. Xvfb + `xwd`: CPU GL, fallback. |
| OB-4 frame debugging | PARTIAL. `apitrace`: record on Wayland, replay frame-exact (161 frames) on a private Xvfb. `renderdoc`: hooks the program, but this build has no Vulkan-on-Wayland and no keyboard-less capture trigger was found (stopped after 3 attempts, see below). Interim: apitrace + Vulkan validation layers. |
| OB-5 series/video | PASS. Screenshot every 0.1 s at 1080p; `--video` -> ffv1. `SDL_RENDER_VSYNC=1` makes the app run at 60 fps instead of ~5000. |
| OB-6 agent sound server | PASS. PipeWire + WirePlumber + pipewire-pulse as `dev`, no systemd/dbus, null sink `agent_sink`. |
| OB-7 recording | PASS. `parec` raw -> `sox` WAV; SDL `disk` driver path also works. |
| OB-8 analysis | PASS. `sox stat`, numpy dominant frequency, spectrogram PNG (0-8 kHz). |
| OB-9 `ourgame-capture` | PASS. One command: display + sound up, program with input file, shots, audio, analysis, log. |
| OB-10 input from file | PASS for the example (`OURGAME_INPUT_FILE`, `<ms> key <name> down|up`, `<ms> quit`). The game repo implements the same for the game. |
| OB-11 end to end | PASS. Space pressed from a file: frame at 1.2 s shows the starfield and "key: Space"; recording has the 440 Hz tone (0.25 s). Now part of `sandbox.sh check`. |

## Results for the environment (side effects of the test)

| Area | Result |
|---|---|
| D-7 host orchestration | Works: `claude -p` / `claude -c -p`; the inner agent's session survived a container rebuild (stored in `ourgame-home`). |
| X-10 env repo exchange | Works. Found and fixed: `push` failed if `host/<branch>` was checked out in the copy -> now detaches first. |
| Injection screening | 2 of 2 screenings CLEAN; the inner agent only asked for packages and file copies into the image. |
| Stop signal (agent hints) | Worked as designed: RenderDoc trigger failed 3 times -> the agent stopped and handed the decision over. |
| Self-correction | The inner agent corrected its own iteration-1 claim (Xwayland screenshots only on a fresh Weston). |
| N-4 reference check | Caught `fusermount3` setuid brought in by `fuse3`. |
| N-5 ASCII | All agent files and commit messages printable ASCII. |
| D-6 git identity | Iteration 1 commit by a placeholder identity; after the host fix, commits by the user. |
| sudo gate | Not needed: packages went through the Dockerfile, not through `sudo zypper`. |

## Findings and fixes

1. **setuid from dependencies** (`fuse3` -> `fusermount3`): stripping setuid/caps and writing the
   N-4 reference moved to the *last* root layer of the Dockerfile, so any later package is covered.
   Also recorded for the planned two-image layout (T-8).
2. **`push` into a checked-out branch** of the container copy: detach first.
3. **`XDG_RUNTIME_DIR` only in the display profile**: `ourgame-capture` needs it in both; the
   tmpfs `/run/user/1000` and the variable moved to the base compose file.
4. **Weston 16.0.2 crash** (kiosk shell + Xwayland after other clients + screenshot): worked around by
   a fresh Weston per `--x11` run. Worth an upstream report.
5. **WAV header from a killed `parecord`** is broken: record raw with `parec`, convert with `sox`.
6. **Process note** (host agent): one `git commit -a` swept unrelated staged-for-later changes into a
   requirements commit; the message was corrected by amend (no remote).

## Open items

- RenderDoc: capture trigger without a keyboard (in-app API in the game once it has a Vulkan
  renderer) or interactive use through noVNC.
- OB-10 for the game itself: input record/replay in the game repo.
- T-8 (base image without graphics) and P-6 (`ourgame-task`) - designed, not built.
- Report Weston crash upstream.

## Cost

Two inner-agent iterations (~13 and ~11 min), two screenings, two image rebuilds (~20 and ~25 min,
both touched the package layer), about 1.5 hours of wall time in total. A one-off
acceptance test, as agreed.
