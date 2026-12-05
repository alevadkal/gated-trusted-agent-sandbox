/* agnt-snbx-input-test: display, input and audio check in the sandbox (P-5, A-3).
 * R - relative mouse mode (capture), Space - 440 Hz tone, F - fullscreen, Esc - quit.
 * Prints events to stdout. Build: cmake -B build -G Ninja && cmake --build build
 * AGNT_SNBX_INPUT_FILE=path replays input from a text file (OB-10/OB-11), one event per line:
 *   <ms since start> key <SDL key name, '_' for space> down|up      e.g. "1000 key Space down"
 *   <ms since start> quit
 * Empty lines and lines starting with '#' are ignored. */
#include <SDL3/SDL.h>
#include <SDL3/SDL_main.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Starfield: stars fly toward the viewer; the mouse in capture mode shifts the view. */
enum { NSTARS = 600 };
static struct { float x, y, z; } stars[NSTARS];

static float frand(float a, float b) { return a + (b - a) * (float)rand() / (float)RAND_MAX; }

static void star_reset(int i, float zmin)
{
    stars[i].x = frand(-1, 1);
    stars[i].y = frand(-1, 1);
    stars[i].z = frand(zmin, 1);
}

static void draw_stars(SDL_Renderer *ren, int w, int h, float lookx, float looky, float dt)
{
    float cx = w * 0.5f - lookx, cy = h * 0.5f - looky, f = (float)(w < h ? w : h);
    for (int i = 0; i < NSTARS; i++) {
        float z0 = stars[i].z;
        stars[i].z -= 0.35f * dt;
        if (stars[i].z <= 0.02f) { star_reset(i, 0.9f); continue; }
        float x0 = cx + stars[i].x / z0 * f * 0.5f, y0 = cy + stars[i].y / z0 * f * 0.5f;
        float x1 = cx + stars[i].x / stars[i].z * f * 0.5f, y1 = cy + stars[i].y / stars[i].z * f * 0.5f;
        Uint8 c = (Uint8)(255 * (1.0f - stars[i].z));
        SDL_SetRenderDrawColor(ren, c, c, (Uint8)(c / 2 + 127), 255);
        SDL_RenderLine(ren, x0, y0, x1, y1);
    }
}

static void beep(SDL_AudioStream *s)
{
    enum { RATE = 48000, N = RATE / 4 };
    static float buf[N];
    for (int i = 0; i < N; i++)
        buf[i] = 0.2f * sinf(2.0f * 3.14159265f * 440.0f * i / RATE);
    SDL_PutAudioStreamData(s, buf, sizeof buf);
}

/* Input replay from AGNT_SNBX_INPUT_FILE: events are pushed into the SDL queue at their time. */
static struct {
    FILE *f;
    int line;
    Uint64 t0;
    bool valid, quit, down;
    Uint64 ms;
    SDL_Keycode key;
} rp;

static void replay_next(void)
{
    char buf[256], cmd[16], name[64], dir[16];
    unsigned long long ms;
    rp.valid = false;
    while (rp.f && fgets(buf, sizeof buf, rp.f)) {
        rp.line++;
        if (buf[0] == '#' || buf[0] == '\n' || buf[0] == '\r') continue;
        int n = sscanf(buf, "%llu %15s %63s %15s", &ms, cmd, name, dir);
        rp.ms = ms;
        if (n >= 2 && strcmp(cmd, "quit") == 0) {
            rp.quit = true;
            rp.valid = true;
            return;
        }
        if (n == 4 && strcmp(cmd, "key") == 0 && (strcmp(dir, "down") == 0 || strcmp(dir, "up") == 0)) {
            for (char *c = name; *c; c++) if (*c == '_') *c = ' ';
            rp.key = SDL_GetKeyFromName(name);
            if (rp.key != SDLK_UNKNOWN) {
                rp.quit = false;
                rp.down = dir[0] == 'd';
                rp.valid = true;
                return;
            }
        }
        fprintf(stderr, "input file: line %d ignored: %s", rp.line, buf);
    }
}

static void replay_pump(SDL_Window *win)
{
    Uint64 now_ms = (SDL_GetTicksNS() - rp.t0) / 1000000;
    while (rp.valid && rp.ms <= now_ms) {
        SDL_Event ev;
        SDL_zero(ev);
        if (rp.quit) {
            ev.type = SDL_EVENT_QUIT;
        } else {
            ev.type = rp.down ? SDL_EVENT_KEY_DOWN : SDL_EVENT_KEY_UP;
            ev.key.timestamp = SDL_GetTicksNS();
            ev.key.windowID = SDL_GetWindowID(win);
            ev.key.key = rp.key;
            ev.key.scancode = SDL_GetScancodeFromKey(rp.key, NULL);
            ev.key.down = rp.down;
        }
        SDL_PushEvent(&ev);
        replay_next();
    }
}

int main(int argc, char **argv)
{
    (void)argc; (void)argv;
    if (!SDL_Init(SDL_INIT_VIDEO | SDL_INIT_AUDIO)) {
        fprintf(stderr, "SDL_Init: %s\n", SDL_GetError());
        return 1;
    }
    printf("video: %s, audio: %s\n", SDL_GetCurrentVideoDriver(), SDL_GetCurrentAudioDriver());

    SDL_Window *win = NULL;
    SDL_Renderer *ren = NULL;
    if (!SDL_CreateWindowAndRenderer("agnt-snbx input test", 960, 540, SDL_WINDOW_RESIZABLE, &win, &ren)) {
        fprintf(stderr, "window: %s\n", SDL_GetError());
        return 1;
    }
    printf("renderer: %s\n", SDL_GetRendererName(ren));

    SDL_AudioSpec spec = { SDL_AUDIO_F32, 1, 48000 };
    SDL_AudioStream *audio = SDL_OpenAudioDeviceStream(SDL_AUDIO_DEVICE_DEFAULT_PLAYBACK, &spec, NULL, NULL);
    if (audio)
        SDL_ResumeAudioStreamDevice(audio);
    else
        fprintf(stderr, "audio: %s\n", SDL_GetError());

    SDL_StartTextInput(win);
    printf("R - mouse capture, Space - sound, F - fullscreen, Esc - quit\n");
    fflush(stdout);

    const char *inpath = SDL_getenv("AGNT_SNBX_INPUT_FILE");
    if (inpath && *inpath) {
        rp.f = fopen(inpath, "r");
        if (rp.f) printf("input file: %s\n", inpath);
        else fprintf(stderr, "input file %s: cannot open\n", inpath);
        rp.t0 = SDL_GetTicksNS();
        replay_next();
    }

    for (int i = 0; i < NSTARS; i++) star_reset(i, 0.05f);
    bool run = true, rel = false, fs = false, focus = true;
    float rx = 0, ry = 0;
    char last[128] = "no events";
    Uint64 prev = SDL_GetTicksNS();
    while (run) {
        SDL_Event e;
        replay_pump(win);
        while (SDL_PollEvent(&e)) {
            switch (e.type) {
            case SDL_EVENT_QUIT:
                run = false;
                break;
            case SDL_EVENT_KEY_DOWN:
                printf("key down: %s%s\n", SDL_GetKeyName(e.key.key), e.key.repeat ? " (repeat)" : "");
                SDL_snprintf(last, sizeof last, "key: %s", SDL_GetKeyName(e.key.key));
                if (e.key.key == SDLK_ESCAPE) run = false;
                if (e.key.key == SDLK_R && !e.key.repeat) {
                    rel = !rel;
                    bool ok = SDL_SetWindowRelativeMouseMode(win, rel);
                    printf("relative mouse: %s%s%s\n", rel ? "on" : "off", ok ? "" : " - ERROR: ", ok ? "" : SDL_GetError());
                }
                if (e.key.key == SDLK_F && !e.key.repeat) SDL_SetWindowFullscreen(win, fs = !fs);
                if (e.key.key == SDLK_SPACE && audio) beep(audio);
                break;
            case SDL_EVENT_MOUSE_MOTION:
                if (rel) { rx += e.motion.xrel; ry += e.motion.yrel; }
                printf("mouse: pos %.0f,%.0f  rel %+.1f,%+.1f%s\n", e.motion.x, e.motion.y,
                       e.motion.xrel, e.motion.yrel, rel ? " [captured]" : "");
                break;
            case SDL_EVENT_MOUSE_BUTTON_DOWN:
                printf("mouse button %d\n", e.button.button);
                SDL_snprintf(last, sizeof last, "mouse button %d", e.button.button);
                break;
            case SDL_EVENT_TEXT_INPUT:
                printf("text: %s\n", e.text.text);
                break;
            case SDL_EVENT_WINDOW_FOCUS_GAINED: printf("focus gained\n"); focus = true;  break;
            case SDL_EVENT_WINDOW_FOCUS_LOST:   printf("focus lost\n");   focus = false; break;
            }
            fflush(stdout);
        }
        Uint64 now = SDL_GetTicksNS();
        float dt = (float)(now - prev) / 1e9f;
        prev = now;
        int w, h;
        SDL_GetRenderOutputSize(ren, &w, &h);
        rx = SDL_clamp(rx, -w * 0.4f, w * 0.4f);
        ry = SDL_clamp(ry, -h * 0.4f, h * 0.4f);
        SDL_SetRenderDrawColor(ren, 4, 4, 16, 255);
        SDL_RenderClear(ren);
        draw_stars(ren, w, h, rx, ry, dt);
        /* crosshair in the center */
        SDL_SetRenderDrawColor(ren, 255, 80, 80, 255);
        SDL_RenderLine(ren, w / 2 - 12, h / 2, w / 2 + 12, h / 2);
        SDL_RenderLine(ren, w / 2, h / 2 - 12, w / 2, h / 2 + 12);
        /* status (SDL built-in font: ASCII only) */
        char status[160];
        SDL_snprintf(status, sizeof status, "mouse capture: %s   focus: %s   fps: %.0f",
                     rel ? "ON" : "off", focus ? "yes" : "NO", dt > 0 ? 1.0f / dt : 0.0f);
        SDL_SetRenderScale(ren, 2, 2);
        SDL_SetRenderDrawColor(ren, 160, 255, 160, 255);
        SDL_RenderDebugText(ren, 8, 8, "R capture  Space beep  F fullscreen  Esc quit");
        SDL_RenderDebugText(ren, 8, 22, status);
        SDL_RenderDebugText(ren, 8, 36, last);
        SDL_SetRenderScale(ren, 1, 1);
        SDL_RenderPresent(ren);
    }
    if (rp.f) fclose(rp.f);
    if (audio) SDL_DestroyAudioStream(audio);
    SDL_Quit();
    return 0;
}
