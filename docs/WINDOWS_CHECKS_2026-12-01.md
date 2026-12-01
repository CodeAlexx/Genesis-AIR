# Genesis AIR: checks for the Windows machine (from the Linux finishing run, 2026-11-30 / 12-01)

Seven lanes finished the Genesis backlog on the Linux 3090 box; one integration pass combined them (branch
`work/integ`). Everything below was written MSVC-compatible but has NOT been compiled or run on Windows. Please run
these after pulling AIR main and Genesis main, rebuilding the compiler (airc.exe), the AIR providers (incl. the new
`toolkits/pcm-output`) and the combined gcompose worker with the regenerated `windows/gcompose-windows.patch`. Report
results in a section at the end of this file; put fixes on a `work/` branch.

## Picture conversion (integration, 2026-12-01; lead decision)
Preview and export now share one conversion that converts AND resizes in a single zscale (zimg) call
(bicubic b = 0, c = 0.6, also for chroma upsampling; docs/CONTROL_COVERAGE.md "One picture conversion
for preview and export"). Scaled masters are resampled by zimg instead of swscale (accepted change).
- The worker needs FFmpeg's zscale filter (libzimg) at run time. This is not new with lane G or this
  change: the Windows worker patch already used zscale for HDR preview and master chains before this run
  (5 uses in the f38dcb8 patch). Confirm the shared MM-AIR runtime (BtbN n9.0.2 win64 gpl-shared,
  windows/ffmpeg-source.json) lists it: `ffmpeg.exe -hide_banner -filters | findstr zscale`.
- D3D11-decoded NV12/P010 pictures reach the conversion through FFmpeg's automatic planar format step
  (lossless on Linux, framemd5 round trips). Prove on Windows that D3D11 and software decode give the
  same bytes on the 5 decode paths (letterbox8, float, u16, rgba, scaled) with lane B's
  `paths_full.c` linked against `fpx_decode.c` (Linux: 0 differences on 1080p60, 4K59.94 and VFR).
- Preview speed with a 4K59.94 source in the real window, and one 300-frame 4K-to-1080p export time
  (Linux: preview 45.5 pictures/s, export 7.9 s, both faster than before the change).
- These gates were failing before the change and pass on Linux now; rerun them on Windows:
  `base_side_transitions.py --previews`, `compound_stabilize.py`, `stabilize_media.py` (preview vs
  export 0.75 px, perspective jitter 0.542 px against a 0.6 px limit), `title_complex_scripts.py` (now
  reads 16-bit masters exactly; needs numpy, which base_side_transitions.py already requires).

## Build
1. AIR: MSVC build of the compiler + runtime + `air_pcm_output` (toolkits/pcm-output), then the usual Windows suite.
   New/changed runtime files: `runtime/windows/air_ui_win32.c` (Ctrl+V / Shift+Insert / WM_PASTE canvas paste,
   capture guard incl. middle button), `air_ui_presenter_win32.cpp` (BGRA handoff, presenter options, presenter
   THREAD = lane B 55816ef0e), `air_proc_pipe_win32.c` (wait recheck), new inline helpers in `air_rt.h` and
   `air_ui_pixels.h`.
2. `runtime/tests/windows_net_tests.c`: new `expired_deadline_polls` (32 idle accepts and 32 idle receives each
   under 100 ms).
3. Worker: `setup-windows.ps1` checks out upstream `5e26dc2` (windows/source-pins.json) and applies
   `windows/gcompose-windows.patch`. The patch is now the combined worker of lanes F, D, C, B and G
   (`git diff 5e26dc2..075a9aa` of the integration worker branch, tree 224a6964; on Linux it applies cleanly to a
   fresh `5e26dc2` checkout and reproduces that tree exactly). `gcompose/Cargo.toml` is unchanged, so `windows/gcompose-Cargo.lock`
   and `windows/gcompose-build.rs` still apply. Linux-only additions (Vulkan preview decode, pthread) are under
   `#ifndef _WIN32`; confirm the MSVC build of `fpx_decode.c` (new: `fpx_exact_frame`, `fpx_exact_rgba8`),
   `fpx_encode.c`, `fpx_gpu.c`.
   Integration change to check: lane B moved the frame encode into `fpx_enc_video_frame_u16` (export pipeline
   thread); lane G's content light measurement now runs there (`hdr_finishing.py` light report covers it).
4. Genesis: `build-windows.ps1 -RunTests` against AIR main `fb27df3ef` (pinned in air-sdk.conf), with that worker.

## AIR tests on Windows
- `stdlib_media_stabilize`, `stdlib_media_stabilize_gpu` (MSVC + NVRTC)
- `stdlib_font_shape` (committed font subsets: must PASS, not skip), `stdlib_font_layout`, `stdlib_text_bidi`,
  `stdlib_text_linebreak`
- `stdlib_media_color`, `stdlib_media_av_sync`, `av_sync_app`
- `stdlib_editor`, `stdlib_portable_editor`, `stdlib_channel` (incl. `channel_read_first` on Winsock: the reset case
  that read-before-credit fixes)
- pcm-output: `audio_clock.py` against `air-pcm-output.dll` (waveOut moved from Genesis unchanged; expects
  `[AIR_PCM_*]` codes)
- `ui_present_mailbox_test` (lane B)

## Genesis gates on Windows
Registered in `tests/windows.ps1` unless marked "(by hand)".
- Effects (lane D): effect params harness, bottom-seam and compound sides, STABGROUP protocol, compound Stabilize
  (needs ffmpeg with libx264 on PATH), `genesis-timer-split`; plus the model tests (transition controls, picture
  memory, editor trim, window cache, clipboard, audio tails, stabilize planning)
- Stabilization (lane F): `cargo test warp_picture_cases` on the combined worker + the AIR checker (by hand);
  `run_tests.py` (by hand); `tests/stabilize_media.py --baseline <previous Genesis-AIR.exe>` (by hand)
- Titles (lane E): `genesis-title-layout.exe`, `title_complex_scripts.py`, `title_typography.py` (the R23
  `--baseline` comparison is EXPECTED to differ: kerning + scaled shadow, accepted). Font chain: `segoeui.ttf`
  (Arabic, Hebrew), `Nirmala.ttf` (Devanagari; some Windows 11 builds ship `Nirmala.ttc`, not yet in the list),
  `seguiemj.ttf` (emoji). Pillow with libraqm for the 4 width checks.
- Audio (lane C): `genesis-audio-clock`, `genesis-audio-device`, `audio_automation_equality.py`,
  `audio_range_export.py`, `audio_echo_tails.py`, `audio_export_length.py`, the updated worker tests
  (`audio_tail_protocol`, `audio_eof_query`, `audio_tail_phase`)
- Finishing (lane G): `hdr_finishing.py`, `av_alignment_export.py`, `tests/finishing_flags.ai`, `precision_media.py`
  (all by hand); existing `hdr_preview`, `native_hdr_color` (registered)
- Playback (lane B): Direct2D partial vs full present read-back and the screenshot-flush path; D3D11 preview with
  `GENESIS_VIDEO_BACKEND` (Linux preview now uses Vulkan video; Windows code unchanged); `picture_queue`
  (`genesis-picture-queue.exe`, registered)

## Interactive, in the real Direct2D window
- Stabilize: Analyze (progress, Cancel, Esc), Motion, Smoothness, Crop, then export
- Filters panel and monitor check (lane D's 17 controls)
- Titles: Arabic, Hebrew, Devanagari titles and captions in monitor and export; inspector and title prompt with
  right-to-left text at 150 % and 200 % scale, caret movement in an RTL draft
- Menus: widths with Segoe UI; COM file pickers still used; Ctrl+= / Ctrl+- zoom (Windows reports VK 187/189,
  which Genesis's zoom check may not match: likely a real bug)
- Play / scrub sound and meters on the real audio device

## Hardware
- Physical A/V alignment: photodiode + microphone per `docs/AV_ALIGNMENT.md` §3, plus `av-sync trace` of a native
  playback trace
- Reference HDR monitor: meter PQ greys at 100, 203 and 1000 cd/m²; confirm the display reads the HEVC metadata
- Clean Windows machine: `docs/CLEAN_MACHINE_SETUP.md` checklist (unverified)

## Results
(Windows machine: add results here.)
