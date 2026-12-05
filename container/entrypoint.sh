#!/bin/bash
# agnt-snbx-dev entry point (section 6). Runs as dev under tini (init: true).
# Profile headless (no WAYLAND_DISPLAY): Xvfb :99 + x11vnc + noVNC on :6080.
# Port 6080 is published only on host 127.0.0.1 (S-5). VNC without a password: every host
# process that can open localhost has access to the container screen (accepted).
umask 022
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    log=/tmp/headless-display.log
    Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp >"$log" 2>&1 &
    for _ in {1..50}; do [[ -S /tmp/.X11-unix/X99 ]] && break; sleep 0.1; done
    x11vnc -display :99 -localhost -rfbport 5900 -forever -shared -nopw -quiet >>"$log" 2>&1 &
    websockify --web /usr/share/novnc 6080 localhost:5900 >>"$log" 2>&1 &
fi
exec "$@"
