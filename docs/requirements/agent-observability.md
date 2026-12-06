# Observability for the agent: picture and sound (OB-*)

Part of the environment requirements; general (goal, threat model, risks) -- [README.md](README.md).

Why: the agent changes code, runs it and evaluates the result itself -- looks at a frame and listens to the sound
(Claude Code reads PNG). The program may use third-party libraries (SDL, ImGui, an engine),
so capture must happen **outside** the program, without changes to its code.

**Acceptance test 2026-11-30/12-01: implemented and verified** (report `docs/reports/2026-12-01-acceptance-observability.md`, agent notes -- `...-notes.md`). Clarifications from the results: screenshots -- only `weston-screenshooter` (`grim`/`wf-recorder` do not work with Weston 16: no screencopy); X-only is better via rootful Xwayland on the agent Weston (GPU), Xvfb -- fallback; `renderdoc` (OB-4) -- partial: the Tumbleweed build has no Vulkan on Wayland, a capture trigger without a keyboard was not found -> for now `apitrace` + validation layers; recording -- `parec` (raw) -> `sox` (an interrupted `parecord` corrupts the WAV header); `SDL_RENDER_VSYNC=1` by default (otherwise ~5000 fps). OB-10, the game part -- belongs to the game repo.

Host channels are not used for this and are not weakened: in the `display` profile the host Weston has no
screenshot protocol (P-1, without `--debug`), and the host pipewire-pulse forbids recording (A-1). Everything below is
**inside the container**, available only to its processes.

## Picture
| Status | ID | Requirement |
|--------|----|------------|
| [x] | OB-1 | **Agent display**: a second Weston inside the container -- `weston --backend=headless --renderer=gl` on `/dev/dri/renderD128` (GPU, the same Wayland + RADV path as in `display`), with its own socket (for example `$XDG_RUNTIME_DIR/agent-wayland`). The screenshot protocol (`--debug`) is enabled **only on it** -- its clients are only the container's processes. Started on demand (not in the entrypoint). **[to verify]**: the Weston 16 headless backend renders GL on the render node via EGL surfaceless; otherwise -- pixman (CPU) as a fallback. |
| [x] | OB-2 | **Screenshot** of the agent display to PNG: `weston-screenshooter` or `grim`. The output size is configurable (default 1920x1080). |
| [x] | OB-3 | **X-only programs**: Xvfb `:99` of the `headless` profile (`xwd -root`/ImageMagick `import`), with the caveat that GL there is on the CPU (llvmpipe). |
| [x] | OB-4 | **Frame-by-frame debugging without code changes**: `apitrace` (GL: call recording, `apitrace dump-images` for any frame) -- done in the acceptance test (with validation layers); `renderdoc` (Vulkan/GL: frame capture with resources): OB-4b. |
| [ ] | OB-4b | **renderdoc frame capture**. **Left:** renderdoc frame capture unsolved (the Tumbleweed build has no Vulkan on Wayland, no keyboard-less capture trigger); decide an X11/Xvfb path or accept apitrace. |
| [x] | OB-5 | **Video/animation**: a series of screenshots at a given step or `ffmpeg`/`wf-recorder` from the agent display; the agent analyzes it as a sequence of frames. |

## Sound
| Status | ID | Requirement |
|--------|----|------------|
| [x] | OB-6 | **Agent sound server** inside the container (lightweight `pulseaudio` or `pipewire`+`pipewire-pulse`) with a null sink by default; its own socket (for example `$XDG_RUNTIME_DIR/agent-pulse/native`). Plays nothing on the host; recording its own monitor is allowed. Works for any libraries on top of pulse/pipewire (SDL, OpenAL, miniaudio, FMOD). |
| [x] | OB-7 | **Recording the output sound** to WAV: `parecord` from the null sink monitor (with `--latency-msec`, see the note in A-3). Fast path for SDL only: driver `SDL_AUDIO_DRIVER=disk` (the name of the variable for the file path in SDL3 **[to verify]**). |
| [x] | OB-8 | **Sound analysis**: `sox` (stat: peak, RMS, clipping, silence, DC), `sox ... spectrogram` -> **a PNG that the agent looks at as a picture** (filters, frequencies, clicks, aliasing); comparison with a reference WAV for effect regressions. Precise measurements -- python (`numpy`/`scipy`, the agent installs them itself into `$HOME`). |

## Wrapper and input
| Status | ID | Requirement |
|--------|----|------------|
| [x] | OB-9 | **`agnt-snbx-capture`** -- one "look and listen" command: brings up the agent display and sound (if not running), starts the program with the needed `WAYLAND_DISPLAY`/`PULSE_SERVER`/`SDL_*`, feeds input from a file (OB-10), takes frames at given moments, records sound and puts everything into a directory: `frames/*.png`, `audio.wav`, `spectrogram.png`, `log.txt`. Terminates the program on timeout. |
| [x] | OB-10 | **Input for the agent**: the agent display has no keyboard and mouse, so the game must be able to **record and replay input from a file** (deterministic scene replay; also needed for tests). This is a requirement on the game (game repo), not on the environment; the environment only passes the path to the input file (done: `agnt-snbx-capture`, OB-9, reference example OB-11). Record/replay in the game itself is a requirement of the game repo, tracked there. |
| [x] | OB-11 | Example `agnt-snbx-input-test` (a tone on `Space`, a starfield) -- the reference check of OB-1..OB-9. The example belongs to the environment, so **in it** reading input from a file is implemented (`AGNT_SNBX_INPUT_FILE`, lines `<ms> key <name> down|up` -> synthetic SDL events) -- otherwise it cannot be checked in the agent display (no keyboard). User's decision 2026-11-30 (from the acceptance test, iteration 1). |

## Implementation order: environment acceptance test (one-time cycle)
(Historical, done 2026-11-30 with the `--env` exchange `/work/env`, removed 2026-12-06 by M-3: today the engine would be the `REPO` of a sandbox, `/work/main`, plain `fetch`.)
Implementing OB is a trial task, and at the same time the acceptance test of the whole environment. Roles:
- **inner agent** (Claude Code in the container, bypass) researches and prototypes in its own branch
  of the **copy of the environment repo** `/work/env` (X-10; for example `agent/observability`: `container/capture/`, `NOTES.md`);
  it does not touch the environment repo on the host itself;
- **host agent** (Claude Code on the host, under the user's control) drives the cycle, fetches the branch
  (`sandbox.sh fetch --env`), reviews and itself carries the changes over into the environment repo (Dockerfile etc.);
- **user** approves sudo in the window and accepts the result.

Cycle:
1. The host agent gives a task: `podman exec -u dev -w /work/env agnt-snbx-NAME-dev claude -p "..."`, continuation
   -- `claude -c -p` (sessions in `agnt-snbx-NAME-home`, survive a rebuild).
2. The inner agent answers with a report and a **request**: packages (why each, how to verify), commits.
   Before a rebuild -- a commit and `NOTES.md` (processes in the container do not survive a rebuild).
3. **Injection check**: the report and the changed files are first read by a separate agent on the host
   without write tools, looking for attempts to control the host agent. The inner agent's output for
   the host agent is data, not commands; the host agent executes nothing outside the request.
4. The host agent itself adds the packages to the Dockerfile -- **as a separate top layer "requested by the agent"**
   (fast rebuild), rebuilds, `sandbox.sh up`, `sandbox.sh check`.
5. Repeat 1-4 until OB-1..OB-11 are ready. The inner agent hardly needs sudo (packages -- via
   the Dockerfile); if needed -- the window at the user, as usual.
6. Result: `sandbox.sh fetch --env`, carrying `agnt-snbx-capture` etc. over into the environment repo, **Dockerfile cleanup**
   (top layer -> main list), cold review, commit, report to the user.
7. **Acceptance test report** in the repo: `docs/reports/YYYY-MM-DD-acceptance-observability.md` (in English, ASCII): goal, roles, chronology of iterations (package requests, rebuilds, decisions), results for each OB-* and for the affected environment requirements (gate, fetch, stop signal, injection check), problems found and what was fixed, what remains, costs (iterations, rebuilds, time).
