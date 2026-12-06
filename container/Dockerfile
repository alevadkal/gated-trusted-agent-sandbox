# agnt-snbx-dev image (T-8) = agnt-snbx-base + graphics, audio, display, agent observability.
# Requirements: docs/requirements/README.md. agnt-snbx-base is built by sandbox.sh first.
# BASE: agnt-snbx-base:latest (installed engine) or :repo (a repo engine, M-2); set by compose.yaml
ARG BASE=agnt-snbx-base:latest
FROM ${BASE}
USER root

# Download cache shared with agnt-snbx-base (see Dockerfile.base, T-1); keep-packages is set there.
RUN --mount=type=cache,target=/var/cache/zypp,sharing=locked \
    zypper --non-interactive ref \
 && zypper --non-interactive install -y --no-recommends \
      # graphics and audio (T-3)
      SDL3-devel sdl2-compat-devel \
      vulkan-devel vulkan-headers vulkan-validationlayers vulkan-tools \
      glslang-devel shaderc spirv-tools \
      Mesa-dri libvulkan_radeon libvulkan_lvp Mesa-libGL-devel Mesa-libEGL-devel Mesa-demo-x \
      libpulse0 libpipewire-0_3-0 pulseaudio-utils \
      # agent observability (OB-*): agent display, sound server, analysis, frame debugging
      weston pipewire pipewire-pulseaudio wireplumber sox ffmpeg-8 apitrace renderdoc xwd \
      libwayland-client0 libwayland-egl1 libwayland-cursor0 libxkbcommon0 libdecor-0-0 \
      xwayland xkbcomp xkeyboard-config xauth \
      # headless display (section 6)
      xorg-x11-server-Xvfb xdpyinfo x11vnc novnc python313-websockify

# SDL3 example: display, input and audio check (P-5, A-3). Source serves as a sample for agents.
COPY --chown=root:root examples/ /usr/share/agnt-snbx/examples/
RUN cmake -S /usr/share/agnt-snbx/examples/sdl3-input-test -B /tmp/b -G Ninja -DCMAKE_BUILD_TYPE=Release \
 && cmake --build /tmp/b && cmake --install /tmp/b --prefix /usr/local && rm -rf /tmp/b

# Agent observability (OB-9): capture tool and its PipeWire/WirePlumber drop-ins.
COPY --chown=root:root --chmod=755 capture/agnt-snbx-capture /usr/local/bin/agnt-snbx-capture
COPY --chown=root:root --chmod=644 capture/pipewire.conf.d/ /usr/share/agnt-snbx/capture/pipewire.conf.d/
COPY --chown=root:root --chmod=644 capture/wireplumber.conf.d/ /usr/share/agnt-snbx/capture/wireplumber.conf.d/
RUN chmod 755 /usr/share/agnt-snbx/capture /usr/share/agnt-snbx/capture/*.conf.d

COPY --chown=root:root --chmod=755 entrypoint.sh /usr/local/bin/agnt-snbx-entrypoint

# LAST root layer on purpose (T-8): strip setuid/caps of everything added above, new N-4 reference.
RUN /usr/local/sbin/agnt-snbx-harden

USER dev
WORKDIR /work
ENTRYPOINT ["/usr/local/bin/agnt-snbx-entrypoint"]
CMD ["sleep", "infinity"]
