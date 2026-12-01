# Clean-machine setup

## Linux: `setup-linux.sh` (proven 2026-11-30)

```sh
sh setup-linux.sh ~/genesis-clean              # prereqs, clone, toolchain, worker, genesis, test
sh setup-linux.sh ~/genesis-clean --stage smoke --media short-clip.mp4   # real-media worker check (OpenCL)
. ~/genesis-clean/genesis-env.sh && genesis-air new
```

The script refuses a non-empty directory, clones Genesis AIR (`--ref`, default `main`) from
GitHub, fetches the AIR commit pinned in `air-sdk.conf` and the worker commit pinned in
`windows/source-pins.json` (one commit each, no history), applies
`windows/gcompose-windows.patch`, builds `airc` (CMake + Ninja, CUDA off), the gcompose worker
(Cargo) and Genesis (`build.sh`), and runs `tests/run_tests.py`. Each stage can be rerun alone
with `--stage`. Logs, pins (`pins.txt`), the AIR compiler cache (`cache/`) and temporary files
(`tmp/`) stay in the directory; the only HOME-level cache it uses is Cargo's registry
(`~/.cargo/registry`, the `cc` and `pkg-config` crates). Missing tools are listed with the
Debian/Ubuntu package names before anything is cloned.

Proof on 2026-11-30 (lane G, Ubuntu with GCC 15.2, CMake 4.2.3, Ninja 1.13.2, Rust 1.93.1, FFmpeg
8.0.1): fresh clones into an empty `~/genesis-work/G/clean-setup` of Genesis AIR f38dcb8, AIR
c99cdc9ab (the then-pinned genesis-sdk commit) and the worker 5e26dc2 + patch (clone 53 s); airc
95 objects in 2 min 26 s (`-j4`); worker 20 s; Genesis 63 s; `run_tests.py` 6 min 41 s with the
same 18 passing gates and 1 BLOCKED (no worker) as the lane A baseline; `--stage smoke` with a
3-second H.264/AAC clip: 90 frames probed, program preview, 24-frame MP4 and waveform written, no
worker left behind. HOME-level caches used: only `~/.cargo/registry`; no ccache/sccache. The test
stage runs without a worker (`GENESIS_GCOMPOSE` unset); `--stage smoke` needs an OpenCL device.
Second proof, 2026-12-01, with air-sdk.conf pinning AIR main 709a25393 (Genesis cloned from the
local repository at lane G's branch, `GENESIS_REPO=file://... --ref work/G`; AIR and the worker from
GitHub): clone 44 s, airc 112 objects in 96 s, worker 12 s, Genesis 30 s, `run_tests.py` output
line-for-line identical to the first proof.

## Windows: checklist (UNVERIFIED: written on Linux, not yet run on a clean Windows machine)

The README's Windows section and `setup-windows.ps1` are the source of truth; this list puts
them in clean-machine order and names what to record at each step. Record every command's exit
status and keep failed attempts.

1. **Machine**: Windows 10/11 x64, a new local user profile, nothing from an earlier Genesis or
   AIR install on PATH. Record `winver`, GPU and driver version (`dxdiag` or Device Manager).
2. **Install**: Git for Windows; PowerShell 7 (`pwsh`); Visual Studio 2022 Build Tools with
   "Desktop development with C++" (MSVC x64, Windows SDK, the bundled CMake); Python 3 with
   Pillow (`py -m pip install pillow`, tests only). Do not install Rust or FFmpeg separately:
   setup installs the pinned Rust into `build-windows/deps` and uses MM-AIR's media runtime.
   Record `git --version`, `pwsh --version`, `cl` banner, `cmake --version`, `py --version`.
3. **MM-AIR runtime**: install MM-AIR (default `C:\MM-Air`). Confirm `C:\MM-Air\ffmpeg.exe` and
   `C:\MM-Air\ffprobe.exe` exist and run (`ffmpeg -version`). For another location pass
   `-MmAirRoot` to setup or set `MM_AIR_ROOT`.
4. **Clone**: `git clone https://github.com/CodeAlexx/Genesis-AIR.git C:\genesis-clean\Genesis-AIR`,
   check out the commit under test; record `git rev-parse HEAD`, and the pins in `air-sdk.conf`
   and `windows/source-pins.json`.
5. **Setup**: in a fresh `pwsh` (not a VS developer prompt): `.\setup-windows.ps1`. Expect: AIR
   SDK clone at the pinned commit in `build-windows/AIR-SDK`, native `airc.exe` built in
   `build-windows/native-compiler-main`, worker source at the pinned commit with the patch applied,
   pinned FFmpeg SDK (digest-checked) used only to build and to fill MM-AIR's
   `share/media/<version>/bin` (identical DLLs only; an existing differing DLL is an error),
   OpenCL headers/loader built, Noto Sans JP downloaded with its digest checked, Rust installed
   locally, `genesis-gcompose.exe` built. Record the final line ("Native media dependencies ready").
6. **Build**: `.\build-windows.ps1 -RunTests`. Expect `Genesis-AIR.exe`, `genesis-native-audio.dll`,
   `genesis-gcompose.exe`, `air-file-publish.exe`, `genesis-media-runtime.txt` (three lines: the
   shared DLL folder, MM-AIR ffmpeg.exe, ffprobe.exe), `OpenCL.dll`, `fonts/`, `licenses/` in the
   repository root, and no FFmpeg executable or codec DLL beside `Genesis-AIR.exe`.
   Record the test summary counts.
7. **No-reuse check**: confirm no earlier `build-windows` tree, `%LOCALAPPDATA%\GenesisAIR` state or
   compiler cache existed before step 5 (or record which did). List HOME-level caches present
   after setup (`%USERPROFILE%\.cargo` should not be used: setup sets `CARGO_HOME` under
   `build-windows/deps`).
8. **Media gates**: `python tests/real_media.py --binary .\Genesis-AIR.exe --worker .\genesis-gcompose.exe
   --stdlib .\build-windows\AIR-SDK\stdlib`, then `tests/pro_media.py` and `tests/precision_media.py`
   (README Tests section). Record pass counts.
9. **Finishing gates** (lane G, once merged): `python tests/hdr_finishing.py --binary .\Genesis-AIR.exe
   --worker .\genesis-gcompose.exe` (PQ/HLG decode, linear light, mastering metadata); the A/V
   export analysis in `docs/AV_ALIGNMENT.md`.
10. **Launch**: `.\Genesis-AIR.exe new` opens a native window (Direct2D, no console); open a
   project, play with sound, export an MP4. Record the window title, that audio is heard, and the
   export's `ffprobe` summary.
11. **Isolation**: rename the MM-AIR folder temporarily and start Genesis: expect a coded
   `[GA_MEDIA_RUNTIME]` error rather than a crash; restore it.
