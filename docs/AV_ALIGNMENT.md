# Audio/video alignment measurement

Three measurements, from the file to the room:

| Level | What it measures | Tool | Where proven |
|---|---|---|---|
| Export | flash frame vs beep sample inside an exported file | `av-sync analyze` (AIR `apps/av-sync`) | Linux, `tests/av_alignment_export.py` |
| Native playback | picture present time vs audio device clock during playback | `GENESIS_WINDOW_PROFILE` trace | needs a native audio device (Windows; Linux once its audio output lands) |
| Physical | light from the display vs sound from the speakers | `av-sync recording` on a sensor + microphone capture | real hardware only |

## The test signal

`av-sync generate DIR --fps 30000/1001 --events 60` writes `sync-source.mkv` (FFV1 picture,
16-bit PCM stereo) and `sync-schedule.txt`. Each event is a one-frame full-white flash and a
one-frame 1 kHz beep that starts on that frame's nearest audio sample, with its first sample at
full level; events are about one second apart with an irregular extra 0..12 frames. Build the
tool with `airc build apps/av-sync/main.ai -o av-sync` from the AIR repository (see its README).

## 1. Export analysis

```sh
genesis-air probe DIR/sync-source.mkv ui.png sync.air     # a project with the source on V1/A1
genesis-air export sync.mp4 sync.air                      # or .mkv for the lossless master
av-sync analyze sync.mp4 --schedule DIR/sync-schedule.txt --report sync.tsv
```

Per event: `video_error_frames` (flash vs scheduled frame), `audio_error_samples` (beep vs
scheduled sample) and `av_error_samples` (beep minus flash, minus the schedule's own sub-sample
placement; positive = sound late). A perfectly aligned file measures 0 on every event.

`tests/av_alignment_export.py --binary build/genesis-air --worker <gcompose> --av-sync <av-sync>`
builds linked V1/A1 projects from 30 and 30000/1001 fps sources (24 events each) and exports the
lossless master and H.264/AAC MP4. Linux, 2026-11-30: every event of all eight exports was found;
untrimmed exports measure 0 frames / 0 samples / 0 A/V samples; with both clips trimmed by seven
frames the video moves -7 frames, the audio -11200 samples (30 fps) or -11211 samples (29.97 fps,
where seven frames are 11211.2 samples) and the A/V error is 0.0 and 0.2 samples.

## 2. Native playback trace

`GENESIS_WINDOW_PROFILE=trace.tsv Genesis-AIR.exe open sync.air`, play from the start through
the last event, stop, close. Every row has `present_begin_ns`/`present_end_ns` (the moment the
native presenter returned), `program_shown` (the frame on screen) and the audio device position
around the present (`samples_before`/`samples_after`, `heard_before`/`heard_after`). For each
flash frame F_k, the first row with `program_shown == F_k` gives the present time and the device
position at that time; the software A/V offset is (device position at present) minus S_k, in
samples. It excludes the display's scan-out/processing latency and the device's output latency.
`av-sync trace trace.tsv --schedule DIR/sync-schedule.txt --report trace-report.tsv` computes it
per event (proven on a synthetic trace; Linux has no native audio device yet, so a real trace needs
Windows, or Linux once its audio output provides the same device clock).

## 3. Physical measurement (Windows machine, real display and speakers)

Equipment: a photodiode or phototransistor module (or a light-sensor board with an analog out)
taped over the monitor area where the flash appears, a microphone 10 cm from the speaker (or the
speaker's line out), and a two-channel audio interface recording both at 48 kHz.

1. Build `av-sync.exe` and generate the source: `av-sync generate C:\sync --fps 30000/1001 --events 60`.
2. Genesis: open the project from step 1 of the export analysis, set the monitor to the size
   used in daily work (fitted preview; fullscreen 4K stays deferred), output device = the real
   speakers, volume at a normal listening level.
3. Start the recorder (2 channels, 48 kHz, WAV): light sensor on input 1, microphone on input 2.
   Record 2 s of silence first.
4. Start Genesis with `GENESIS_WINDOW_PROFILE=C:\sync\trace.tsv`, press Play from frame 0 and let
   all events play; stop the recorder after the last event.
5. `av-sync recording capture.wav --schedule C:\sync\sync-schedule.txt --light-channel 0 --sound-channel 1 --report physical.tsv`
   prints sound minus light per event (ms) and the min / max / mean.
6. Repeat with the system's other output devices (e.g. HDMI audio) and with Bluetooth off/on;
   keep every run's capture, trace and report.
7. Compare: physical offset minus the trace's software offset (step 2 above) = display latency
   minus speaker latency for that device chain.

Report the display model and mode, the audio device and API, the sensor position, and every
event's value, not only the mean.
