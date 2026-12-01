/* TEST-ONLY Linux stand-in for genesis-native-audio ("X11 + null clock").
 *
 * Same C ABI and contract as windows/native_audio.cpp (air_genesis_audio: start, stop,
 * clock, levels, queue, timer-resolution; 48 kHz stereo 16-bit WAV blocks of at most
 * 16 MiB; at most four queued blocks). It plays nothing: a virtual device consumes queued
 * samples in real time from CLOCK_MONOTONIC and, like a real device, stops advancing when
 * its queue runs dry (underrun) and resumes when a block arrives. Never shipped, never part
 * of a Genesis build; it exists so the Linux window loop and the unchanged cadence analyzer
 * (tests/window_timing.py) can run under Xvfb. Measurements made with it are labelled
 * "X11 + null clock" and are not Windows or speaker evidence.
 *
 * Build: cc -std=c11 -O2 -shared -fPIC null_audio_linux.c -o DIR/genesis-native-audio.so
 * Use:   AIR_CABI_PATH=DIR genesis-air ...
 */
#define _POSIX_C_SOURCE 200809L
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RATE 48000u
#define MAX_BLOCKS 4u
#define MAX_FILE (16u * 1024u * 1024u)

typedef struct block { int16_t *pcm; uint64_t start, frames; } block;

static block blocks[MAX_BLOCKS];
static unsigned count;
static int open_device;
static uint64_t queued_frames;   /* frames ever queued since start */
static uint64_t played;          /* device position: frames consumed */
static uint64_t last_ns;         /* when `played` was last advanced */
static double remainder_frames;
static char reply[256];

static uint64_t now_ns(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec;
}

static void release_all(void) {
    for (unsigned i = 0; i < count; ++i) free(blocks[i].pcm);
    count = 0;
}

/* Advance the virtual cursor; it never passes the queued end (a starved device stops). */
static void advance(void) {
    const uint64_t t = now_ns();
    if (played < queued_frames) {
        const double gained = (double)(t - last_ns) * RATE / 1e9 + remainder_frames;
        uint64_t whole = (uint64_t)gained;
        remainder_frames = gained - (double)whole;
        if (played + whole >= queued_frames) { whole = queued_frames - played; remainder_frames = 0.0; }
        played += whole;
    } else {
        remainder_frames = 0.0;
    }
    last_ns = t;
    /* Completed blocks are reclaimed, as WHDR_DONE blocks are on Windows. */
    unsigned kept = 0;
    for (unsigned i = 0; i < count; ++i) {
        if (blocks[i].start + blocks[i].frames <= played) { free(blocks[i].pcm); continue; }
        blocks[kept++] = blocks[i];
    }
    count = kept;
}

static const char *failure(const char *code, unsigned detail) {
    snprintf(reply, sizeof reply, "[GA_AUDIO_%s] Null audio error %u", code, detail);
    return reply;
}

static uint32_t le32(const unsigned char *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24; }
static uint16_t le16(const unsigned char *p) { return (uint16_t)(p[0] | p[1] << 8); }

/* Same acceptance as the Windows adapter: PCM, 2 channels, 48000 Hz, 16-bit, block align 4. */
static int16_t *wave(const char *filename, uint64_t *frames) {
    FILE *file = fopen(filename, "rb");
    if (!file) return NULL;
    if (fseek(file, 0, SEEK_END) != 0) { fclose(file); return NULL; }
    const long size = ftell(file);
    if (size < 44 || (unsigned long)size > MAX_FILE) { fclose(file); return NULL; }
    rewind(file);
    unsigned char *raw = malloc((size_t)size);
    const int read = raw && fread(raw, 1, (size_t)size, file) == (size_t)size;
    fclose(file);
    if (!read || memcmp(raw, "RIFF", 4) || memcmp(raw + 8, "WAVE", 4)) { free(raw); return NULL; }
    int format = 0;
    for (size_t at = 12; at + 8 <= (size_t)size;) {
        const uint32_t length = le32(raw + at + 4);
        if (length > (size_t)size - at - 8) break;
        if (!memcmp(raw + at, "fmt ", 4)) {
            if (length < 16) break;
            const unsigned char *f = raw + at + 8;
            format = le16(f) == 1 && le16(f + 2) == 2 && le32(f + 4) == RATE && le16(f + 14) == 16 && le16(f + 12) == 4;
        } else if (!memcmp(raw + at, "data", 4) && format && length && length % 4 == 0) {
            int16_t *pcm = malloc(length);
            if (pcm) memcpy(pcm, raw + at + 8, length);
            *frames = length / 4u;
            free(raw);
            return pcm;
        }
        at += 8 + length + (length & 1u);
    }
    free(raw);
    return NULL;
}

const char *air_genesis_audio(const char *operation, const char *filename);
const char *air_genesis_audio(const char *operation, const char *filename) {
    if (!operation || !filename) return failure("ARGUMENT", 0);
    if (!strcmp(operation, "stop")) {
        release_all();
        open_device = 0; queued_frames = 0; played = 0; remainder_frames = 0.0;
        return "ok";
    }
    if (!strcmp(operation, "timer-resolution")) return "0";
    if (!strcmp(operation, "start")) {
        release_all();
        open_device = 1; queued_frames = 0; played = 0; remainder_frames = 0.0; last_ns = now_ns();
        return "ok";
    }
    if (!open_device) return failure("CLOSED", 0);
    advance();
    if (!strcmp(operation, "clock")) {
        snprintf(reply, sizeof reply, "%llu %u", (unsigned long long)played, count);
        return reply;
    }
    if (!strcmp(operation, "levels")) {
        int left = 0, right = 0;
        for (unsigned i = 0; i < count; ++i) {
            const uint64_t begin = played > blocks[i].start ? played : blocks[i].start;
            const uint64_t limit = played + 2400u, finish = blocks[i].start + blocks[i].frames;
            const uint64_t end = limit < finish ? limit : finish;
            for (uint64_t at = begin; at < end; ++at) {
                const int l = abs((int)blocks[i].pcm[(at - blocks[i].start) * 2u]);
                const int r = abs((int)blocks[i].pcm[(at - blocks[i].start) * 2u + 1u]);
                if (l > left) left = l;
                if (r > right) right = r;
            }
        }
        snprintf(reply, sizeof reply, "%f %f", left / 32768.0, right / 32768.0);
        return reply;
    }
    if (!strcmp(operation, "queue")) {
        if (count >= MAX_BLOCKS) return failure("QUEUE_FULL", 0);
        uint64_t frames = 0;
        int16_t *pcm = wave(filename, &frames);
        if (!pcm) return failure("WAVE_FORMAT", 0);
        if (played >= queued_frames) last_ns = now_ns(); /* a starved device restarts now */
        blocks[count].pcm = pcm;
        blocks[count].start = queued_frames;
        blocks[count].frames = frames;
        count += 1;
        queued_frames += frames;
        return "ok";
    }
    return failure("OPERATION", 0);
}
