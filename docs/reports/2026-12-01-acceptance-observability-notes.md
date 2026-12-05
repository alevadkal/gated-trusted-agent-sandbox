# NOTES: agent observability (OB-1..OB-11)

Branch `agent/observability` (rebased on `host/master`). In-container agent, no sudo used.
Iteration 1 (2026-11-30): research + package request. Iteration 2 (2026-11-30): packages installed
by the host agent; `ourgame-capture` implemented; input replay in the example; end-to-end OB-11.

## 1. Results per requirement (iteration 2, installed packages, no LD_LIBRARY_PATH tricks)

| ID | Status | What was run / observed |
|---|---|---|
| OB-1 | WORKS | `weston 16.0.2 --backend=headless --renderer=gl --shell=kiosk --debug`: log `Using rendering device: /dev/dri/renderD128`, `GL renderer: AMD Radeon RX 7900 XTX (radeonsi ...)`. Socket in container tmpfs `$XDG_RUNTIME_DIR/ourgame-agent/agent-wayland`. Started on demand by `ourgame-capture`, not in entrypoint. |
| OB-2 | WORKS | `weston-screenshooter` (needs `--debug`, protocol `weston_capture_v1`). Size = `--size WxH` (default 1920x1080); kiosk shell makes the app fullscreen. PNGs checked visually. |
| OB-3 | WORKS, both ways | `--x11`: rootful Xwayland on a fresh per-run agent Weston -> GL = radeonsi (GPU), screenshots via weston-screenshooter (glxgears and SDL x11 checked). `--xvfb`: private Xvfb -> llvmpipe (CPU), screenshots via `xwd -root | ffmpeg -f xwd_pipe` (checked). See issue 1 (Weston crash) for why `--x11` uses its own Weston. |
| OB-4 apitrace | WORKS | `ourgame-capture --apitrace` -> `apitrace trace --api egl` on Wayland: 161-frame trace of the example. Replay needs an X display even with `--headless` (`error: unable to open display :99`): `DISPLAY=:N eglretrace --headless -s dump/f -S '*/frame' app.trace` on a private Xvfb -> 161 PNGs, frame-exact (shows "key: Space"). `apitrace dump-images` is the same thing and also needs DISPLAY. |
| OB-4 renderdoc | PARTIAL | `renderdoccmd capture` launches and hooks the app. (a) This build has NO Vulkan Wayland support: `Installed Vulkan doesn't implement the VK_KHR_wayland_surface extension` -> use X11 (`--x11`/Xvfb), there `renderer: vulkan` works. (b) Capture TRIGGER not solved: no keyboard (F12), no python module packaged; `qrenderdoc --python script.py` hangs before running the script (tried `QT_QPA_PLATFORM=offscreen` and `xcb` on Xvfb; 3 attempts, stopped per stop rule). See issue 3. |
| OB-5 | WORKS | `--every 0.1` gave 19 frames in 2 s at 1920x1080 (shooter ~50 ms each); `--video` -> `video.mkv` (ffv1, ffprobe ok). App frame rate 60 with `SDL_RENDER_VSYNC=1` + `--refresh-rate=60000` (without vsync it ran ~5000 fps). |
| OB-6 | WORKS | private `pipewire` + `wireplumber` + `pipewire-pulse` as `dev`, no systemd/dbus, drop-ins in `container/capture/*.conf.d` (null sink `agent_sink`, monitors disabled). Only harmless rtkit/dbus errors in logs. Never uses `/run/ourgame-audio` or `/run/ourgame-display`. |
| OB-7 | WORKS | `parec --latency-msec=20 -d agent_sink.monitor` raw -> `sox` -> `audio.wav` (48 kHz s16 stereo). SDL fast path `--sdl-disk`: `SDL_AUDIO_DRIVER=disk SDL_AUDIO_DISK_OUTPUT_FILE=...`, raw F32LE parsed from SDL's own log line and converted -> 439.5 Hz detected. |
| OB-8 | WORKS | `audio-stat.txt` = `sox stat` + numpy (installed with apitrace) dominant frequency of loudest block, non-silent duration; `spectrogram.png` mono 0..8 kHz. |
| OB-9 | WORKS | `container/capture/ourgame-capture`, see section 3. |
| OB-10 | DONE (example) | `ourgame-input-test` reads `OURGAME_INPUT_FILE`; format below. Real game: same env var, game repo implements it. |
| OB-11 | PASSES | `ourgame-capture -t 5 -s 0.5,1.2,2 -i space.input -- ourgame-input-test` (local build): exit 0 at 2.65 s via `quit` line; frame at 1.2 s shows starfield and `key: Space`, `fps: 60`; audio peak 0.200 (= beep amplitude), dominant ~440 Hz, non-silent 0.34 s (beep is 0.25 s), visible in spectrogram. |

Package verify column (iteration 1) re-run: `weston --version` = 16.0.2; `sox` sine stat RMS 0.707107,
spectrogram PNG written; ffmpeg has `png`, `ffv1`, `libvpx(-vp9)` encoders; `openh264` not installed;
`renderdoccmd version` = v1.44 (APIs Vulkan, GL, GLES); `apitrace` wrappers `egltrace.so glxtrace.so`;
python3.13 has numpy 2.5.3 and PIL. No further packages needed.

Correction to iteration 1: I wrote that rootful Xwayland "is captured by weston-screenshooter"; I had
only checked `glxinfo` then. It is true only on a fresh Weston, see issue 1.

## 2. OB-10 input file format (example `container/examples/sdl3-input-test/main.c`)

```
# comment
<ms since start> key <SDL key name, '_' instead of space> down|up     e.g. 1000 key Space down
<ms since start> quit                                                  pushes SDL_EVENT_QUIT
```
Events are pushed into the SDL queue (`SDL_PushEvent`) when their time has passed; bad lines are
reported on stderr and skipped. Sample: `container/examples/sdl3-input-test/space.input`.
Builds warning-free with `-Wall -Wextra` (gcc), ASCII only.

## 3. `ourgame-capture`

```
ourgame-capture [options] -- PROGRAM [ARGS...]
ourgame-capture up [--size WxH] | down | status
  -o DIR  -t SEC(10)  -s LIST(1)  --every SEC  --video  -r WxH(1920x1080)  -i FILE
  --x11 | --xvfb  --sdl-disk  --no-audio  --no-vsync  --apitrace
```
Output: `frames/NNNN_tS.mmm.png`, `audio.wav`, `audio-stat.txt`, `spectrogram.png`, `log.txt`
(header with command and env, program stdout/stderr, timeline), optional `video.mkv`, `app.trace`,
`x.log`, `weston-x11.log`. Prints a short summary; exit code = program's, 124 on timeout.

Lifecycle: state in `$XDG_RUNTIME_DIR/ourgame-agent/` (mode 700). Weston and the audio daemons are
started with `setsid` and reused by later runs (`up` is idempotent, `down` stops them; previous logs
kept as `*.log.old`). Per run: `parec` starts first, program runs in its own session/process group
with overridden env (`WAYLAND_DISPLAY` absolute path, `SDL_VIDEO_DRIVER=wayland`, `PULSE_SERVER`,
`SDL_AUDIO_DRIVER=pulseaudio`, `SDL_RENDER_VSYNC=1`, `OURGAME_INPUT_FILE`; `DISPLAY` unset unless X
mode). Timeout: SIGTERM to the group, SIGKILL after 2 s. `parec` is stopped with SIGTERM (background
jobs of a non-interactive shell ignore SIGINT) and its raw output converted (a killed `parecord`
leaves a WAV header with zero sizes - found the hard way). Config drop-ins are looked up next to the
script, else in `/usr/share/ourgame/capture` (override: `OURGAME_CAPTURE_DATA`).

## 4. For the host agent: install into the image (I did not edit these files)

Dockerfile, after the `COPY examples/ ...` + cmake layer (build context is `container/`):
```
# Agent observability (OB-9): capture tool and its PipeWire/WirePlumber drop-ins.
COPY --chown=root:root --chmod=755 capture/ourgame-capture /usr/local/bin/ourgame-capture
COPY --chown=root:root --chmod=644 capture/pipewire.conf.d/ /usr/share/ourgame/capture/pipewire.conf.d/
COPY --chown=root:root --chmod=644 capture/wireplumber.conf.d/ /usr/share/ourgame/capture/wireplumber.conf.d/
RUN chmod 755 /usr/share/ourgame/capture /usr/share/ourgame/capture/*.conf.d
```
(`--chmod=644` on a directory COPY also applies to the created dirs, hence the `chmod 755`.)
The existing examples layer rebuilds `ourgame-input-test` with input replay and also installs
`space.input` to `/usr/share/ourgame/examples/sdl3-input-test/space.input`.
Packages: the top "requested by agent" layer is final as is (no additions); merge into the main list.
`sandbox.sh`: no change required. Optional check for `container/check-sandbox.sh` (both profiles):
```
out=$(mktemp -d)
ourgame-capture -o "$out" -t 5 -s 1.2 -i /usr/share/ourgame/examples/sdl3-input-test/space.input \
    -- ourgame-input-test > "$out/summary" 2>&1
grep -q 'GL renderer: AMD\|GL renderer: .*radeonsi' "$XDG_RUNTIME_DIR/ourgame-agent/weston.log" # GPU (OB-1)
ls "$out"/frames/*.png && grep -q 'Dominant frequency: *4[34][0-9]' "$out/audio-stat.txt"         # OB-2/7/8
ourgame-capture down; rm -rf "$out"
```
(GPU check: only on hosts with the AMD card; otherwise check `Using GL renderer`.)

## 5. Remaining issues / risks

1. Weston 16.0.2 kiosk-shell SEGFAULT (gdb: SIGSEGV in `kiosk-shell.so` from a wayland request):
   repro = agent Weston (kiosk, 1920x1080) -> an SDL client connects and exits -> rootful Xwayland
   connects -> `weston-screenshooter` -> Weston dies, Xwayland "Broken pipe". With
   `--shell=desktop`: no crash; on a fresh kiosk Weston: no crash. Workaround in place: `--x11`
   starts its own fresh Weston per run. Worth an upstream report (needs debuginfo for a real bt).
2. `--debug` on the agent Weston exposes `weston_debug_v1` + capture to all container clients
   (accepted per OB-1; container-only socket).
3. RenderDoc: no Vulkan Wayland support in this build; capture trigger without keyboard unsolved.
   Options: (a) in-app API (`RENDERDOC_GetAPI` + `TriggerCapture`, code change in the game, against
   the "no code changes" idea of OB-4); (b) human uses `qrenderdoc` via noVNC (profile headless);
   (c) find why `qrenderdoc --python` hangs (maybe needs a writable config/first-run dialog);
   (d) rely on apitrace for GL and on Vulkan validation layers. Recommend (d) now, (a) when the game
   has a Vulkan renderer.
4. apitrace replay needs an X display; `ourgame-capture` does not automate replay yet (agent runs
   `eglretrace` on Xvfb, or on `--x11`-style Xwayland for GPU). Could add `ourgame-capture replay`.
5. Timing: audio.wav starts ~0.2 s before the program; the tone at program time 1.0 s appears at
   ~1.3-1.45 s in the WAV (parec lead + program start-up + audio latency). Frames are named with
   program time. Not sample-exact; for exact sound regression use `--sdl-disk`.
6. SDL with libdecor prints `Gdk-CRITICAL gdk_seat_get_keyboard` on headless Weston (no seat). Harmless.
7. FFT bin with the default 16384 window is ~2.9 Hz; on short WAVs (< 16384 frames) it falls back to
   2048 (~23 Hz).
8. `pkill -f <pattern>` inside agent shells kills the agent's own shell when the pattern is in its
   command line (happened twice during testing) - the tool uses pid files, not pkill.
