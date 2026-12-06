#!/bin/bash
# agnt-snbx-dev entry point (section 6). Runs as dev under tini (init: true).
# Profile headless (no WAYLAND_DISPLAY): Xvfb :99, a screen without a viewer (programs and
# screenshots of agents; to watch: profile display). No VNC/noVNC (review 2 F1, 2026-12-06).
umask 022
if [[ -z "${WAYLAND_DISPLAY:-}" ]]; then
    log=/tmp/headless-display.log
    Xvfb :99 -screen 0 1920x1080x24 -nolisten tcp >"$log" 2>&1 &
    for _ in {1..50}; do [[ -S /tmp/.X11-unix/X99 ]] && break; sleep 0.1; done
fi
exec "$@"
