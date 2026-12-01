# Windows professional editing acceptance

## R19 checkpoint status

The installed checkpoint is `pro-native-edit-export-r19-2026-10-13`. Its normal
build, all 92 fresh background reports, isolated device, native Unicode title/
master, paired edits and active Cancel/same-target retry pass. Both strict
bounded 1080 and fitted 4K cadence runs pass. All six native Delay/Reverb export
variants and independent picture/PCM checks pass. Exact coherent products are
published to root and fresh actual-root 4K workflow/module/owned Close
verification passes. The accompanying sanitized archive and verification
receipt preserve current evidence and separately scoped historical failures.
These scoped results do not establish universal professional-editor acceptance.

R19 retains shared AIR application/controller/theme code with reusable
Win32/Direct2D and Windows audio adapters and the shared MM-AIR media runtime.
It adds owned timing-row chunk buffering and flushes after playback retirement;
the 46-column trace, 50,000-row cap, parser and strict cadence gates are unchanged.
R18's two successful strip-arrival assignments coalesce passive damage while
retaining the 33 ms fallback. No timing threshold was relaxed for R19.

Current coherent identities (R23 title typography on top of R22, published
2026-10-13; see the [R23 notes](TITLE_TYPOGRAPHY_R23_2026-10-13.md) and the
[R22 checkpoint](PRO_EDITING_R22_2026-10-13.md)):

- App: `c0e82010116df8649777a479d1df76f9a9897ee2e94315b4130fcf468de89593`.
- Audio DLL: `883b5a92237d531f05f2167f3faecc1265235f79dfd48e8a35fbd56b43906729`.
- Worker: `9c5c8057b49c4c40afbb18a5a5daadd83de7457d5d4eaaf9f8260c90440af44d` (unchanged from R22).
- Frozen source SHA: `e39a0cc2c3a1d15674d60881f9b2dbef8c6fca92622cc07768a1cc13f29be2a7`.
- Build receipt SHA: `489ff07d56288c0fbb29255c38b28092f9a9476c4841e25e073622fd89d6c6d8`.
- Background receipt SHA: `556ad9658ccf0d24f07b847295d87764603abdde16853f2ebce40ed12b348cfa`.

R19 identities (app `a2d950cb…`, audio DLL `f6885bec…`, worker `079171d5…`) remain
the subject of the R19 receipts and cadence results below; R22 did not rerun the
native desktop cadence recorders.

Unless a full filename is given, receipt paths below are relative to
`build-windows/pro-native-edit-export-r19-2026-10-13/`.

| Requirement | Current evidence and tested scope |
|---|---|
| Coherent build and shared regressions | Normal build passes. Complete BackgroundOnly driver and collector join exit 0 with 92 fresh isolated reports, no root-report substitution; `build-windows/pro-native-edit-export-r19-2026-10-13-background-receipt.json`, SHA `83491dd2b58e707f525af3e51f8f841d125235b438988721b8ec484034626959`. Linux recorder shared-model component passes 14 cases/2,770 checks, receipt `linux-recorder-1/receipt.json`, SHA `708e4c410dd85fe1422341ebce190e647a6ea0042b08e8242a34e55a1a0752fb`; no native Linux UI claim. |
| Linked V1 pictures/A1 audio and dependable edits | Actual paired split at 120, one Undo/Redo (2/4 clips), head trim to 150, Undo/Redo (120/150), Save As/reopen with separate V1 pictures/A1 waveform. Locking A1 returns `GA_LINKED_SPLIT`, retains saved bytes and pending Redo. `native-workflow/edits-attempt1/native-workflow-receipt.json`, SHA `1ee3865a902b397159b972bd2f6d2a690486ce678a88c5ec405a31f01db8d325`, binds actual modules and normal owned Close. |
| Durable project geometry and audio history | Independent complete-graph reconstruction from the original seed verifies masks 1/2, paired geometry, original full `audio_context`, split/head crop, exact Redo snapshots and locked-refusal byte identity. `native-workflow/edits-attempt1/saved-graph-verification-1.json`, SHA `dad27514dd26f037d6a302bb97657ba5ab47c9960a8ea6a61f5e3e95757190ad`. This file-only check does not decode edited PCM or prove effect-tail equality. |
| Titles can be edited, saved and rendered | Fresh native multiline `café\nCUT`, Undo/Redo, Save As/reopen, A1 gain .75/clip gain .5 and File SDR16 lossless export; normal owned Close. Native receipt SHA `4aa937aedf130ab5f35007a9d57d3ad25ae36ea77619544ef4dd09b4e231a9b8`. Independent `native-title-export-1/rendered-receipt.json`, SHA `f737e37b131731cad1ba7b0050791da2e922664351e187c43630575931c4fbc7`, checks all 30 pictures, glyph interiors/placement and exactly 48,000 stereo PCM frames. Outside-title RGB16 and PCM maximum errors are 0; exact antialias edges are not compared. |
| Exposed controls, effects and automation | Current background reports cover shared inspector, keyframe/transition dispatch, supported evaluated pixels/PCM, saved/reloaded state and refusal transactions. [Control coverage](CONTROL_COVERAGE.md) lists these gates and remaining parameter/composition limits. Earlier native gain-key and transition UI receipts retain their original binary scope; R19 does not inherit exhaustive native control acceptance. |
| Isolated audio device and Stop | `device/receipt.json`, SHA `32bfc96d1c2d5d9453bcbde73dd7d7d506fa110e5e6d955124f4e5477b4b7e01`: 18.994 seconds, 2,357 polls/24 buffers, −0.331 ms drift/0.444 ms phase range, zero drain/resume shortfall and restart zero. Stereo/pan/silent postmix levels and immediate Stop pass; owned jobs close. This is not physical hearing or native A/V timing. |
| Native 1080 steady presentation | Strict accepted first epoch, ordinary fitted 480×270: 154.6858228 native /154.68322916666668 device seconds, 9,282 changed pictures (60–9341), 59.999034378217104/s, max gap 26.0417 ms. `cadence-1080/attempt1/accepted-summary.json`, SHA `26a704b644cd77967110e089a3b747ed5e75da1cf0a303fe176b5e202dd12d29`; raw SHA `599419857cb25d30867733d78d0189235c1f99988359b5fad216c9c5c9b77780`. |
| Native fitted 4K steady presentation | Strict accepted first epoch, ordinary fitted 480×270: 165.3517818 native /165.34902083333333 device seconds, 9,912 changed pictures (60–9971), 59.93887632845575/s, max gap 28.1663 ms. `cadence-4k/attempt1/accepted-summary.json`, SHA `29220b1106aab55486875774ce720c5295ed69f5347eb6a5b1e94735c10d799c`; raw SHA `7779ae9f89b691c9507d8d8ff722a1234d13a7bf24b1396d81ac8a26409787c5`. Both steady runs have zero omissions/repeats/backward/early/over-two-frame-late presentations, queue exhaustion and overwrites; max jump/lag 1. |
| Active export Cancel and exact same-target retry | Actual Cancel at 2%, target/sidecars absent and owned export worker joined before retry of the identical filename. Independent `native-workflow/edits-attempt1/same-target-export-receipt-2.json`, SHA `457c89f594593c14222b862a1fcf5e6db5dc77cb095d0daaed15ac625dff2d5d`: all 12 real-1080 RGB16 pictures/74,649,600 channels have error 0 within 5 codes; exactly 9,600 stereo PCM frames/19,200 values have max error `1.3422294387055445e-7` within 2e-6. All owned decoders join. |
| Native tails and exact endpoint export | **Pass**, `native-tail/six-qualification-summary-1.json`, SHA `1c59d588978f0b53e79c13f11a23394eabda355d5b04913a60b2e89b6afc1c0e`. Delay unmarked/marked-body/tail-only exports contain 71/60/7 pictures and 112,800/96,000/10,400 stereo PCM frames; Reverb counterparts contain 69/60/5 pictures and 109,152/96,000/6,752 PCM frames. All compared RGB16 values have error 0 within unchanged 5 codes; maximum PCM float error is `1.1894735507667065e-7` within 2e-6. All twelve native/numeric helpers join exit 0 and saved authored graphs remain bound. Delay Loop trace observes 19 actual 70→0 resets, 18 with complete 112,800-sample witnesses; the resumed-origin reset is distinguished. Source runs 0–59 while Program holds 38. No native Reverb Loop or physical hearing claim. |
| Installed root and accompanying evidence | **Publication and root-ready pass**. Publication SHA `7d684d88f115b7c9ae1a98a6d2c703f20a2c53b9adae23544cc156b44829e084`; `build-windows/pro-native-edit-export-r19-2026-10-13-root-ready.json`, SHA `c791b500a716ac44b74a6d1f12cee8a2a3a765e967c53c4435708474fb1029ac`. Actual root PID 43712/window 40373622 loads exact current app/audio. Ordinary maximized private 4K project shows separate V1 thumbnails/A1 waveform, neutral unmuted A1 and nonblank scopes. Completed scrub at 4:59 aligns picture/time/footer/marker/scopes; Play at 18:41 has stereo meters and Follow paging both tracks with Source held zero. Pause/Stop hold 26:21 and clear meters; Start shows zero/first picture. Save As creates a new private project; normal Close confirms editor and observed workers absent. The accompanying archive and its receipt preserve these observations; no physical hearing/cadence claim is inferred from this functional root inspection. |

The cadence parser retains the fixed startup/final-half-second selection and all
raw rows. The accepted steady windows contain 2 and 17 input rows respectively;
no input rows are excluded. Startup/shutdown repeats and queue-empty observations
remain outside those steady windows in the raw epochs. Bounded software
presentations do not prove physical scanout, speaker/display synchronization,
whole-source sustained playback or every raw presentation being unique.

## Practical limits

- Native UI acceptance here is Windows only. Shared Linux model checks are not
  desktop parity. Fullscreen 4K is explicitly deferred by the user; compound
  4K60, all footage and whole-source sustained playback remain unqualified.
- Mappings for 31 video/20 audio filters and representative master/preview checks
  do not establish every parameter, order, animated curve or composition (R19
  scope). Since 2026-11-30 every picture parameter, 12 measured stack-order pairs
  and all 38 key interpolation modes have Linux model/compositor receipts against
  an independent reference ([coverage](CONTROL_COVERAGE.md#effect-parameters-stack-order-key-curves-and-seam-sides-on-2026-11-30));
  they still need the Windows run listed there.
  Track/audio-filter automation and live scrub sound remain incomplete. Clip Pan
  curves render exactly over memoryless chains since R22
  ([R22 checkpoint](PRO_EDITING_R22_2026-10-13.md)); before stateful filters they
  stay refused.
- Supported direct forward static 44.1/48 kHz endpoint graphs preserve actual
  EOF with the existing five-second total tail budget. Delay/Reverb retained
  cuts have a restricted unit-rate/phase/filter domain; Normalize stays
  body-capped. Unsupported nested, reverse, animated/fade-key or new extent-tail
  combinations retain coded refusals. Missing source handles and unavailable
  history prefixes cannot be invented by retime. No blanket all-effect-tail
  edit acceptance follows from these scoped proofs.
- Program presentation can continue past authored video with black pictures;
  authored clip lengths remain unchanged. Unmarked default export uses actual
  accepted PCM EOF, and explicit MarkOut is a hard exclusive crop without
  ceil-frame silence padding. The six measured native tail outputs pass in
  their declared domain; unsupported tail/history combinations remain guarded.
- Upper transitions have maintained side-processing and lower-gap pixel gates.
  At R19, nonzero PiP rotation on transition sides, direct compound clips as
  transition sides and incoming overlay-only edits on base transitions were
  refused (rotated upper sides render since R25). Since 2026-11-30 (`work/D`,
  Linux receipts) bottom seams compose Blend/Size & Position (including rotation)/
  Chroma-key sides against a transparent lower picture, and direct compound sides
  have bottom and upper seam pixel gates; Windows runs are pending.
- Since 2026-12-01 (`work/D`, Linux receipts) an analyzed Stabilize on a compound
  clip renders (`STABGROUP` warp of the group picture, `compound_stabilize.py`), and
  a Timer keeps counting across Split and head trims (`timer_split.py`; needs the
  AIR `std.ui.editor` change on work/gen-D). A never-analyzed compound Stabilize
  still refuses with `GA_VIDEO_NESTED_HISTORY`. Windows runs are pending.
- R24 (2026-11-30, measured on Linux; Windows native proof pending): titles,
  timer and captions are shaped by AIR's OpenType engine (kerning, ligatures,
  Arabic joining, Indic reordering, marks) and laid out by the full Unicode
  bidi and line-breaking algorithms. Titles add start/end alignment, direction,
  wrap width, kerning/ligature switches, tracking, line spacing, gradient fill,
  outline colour and shadow distance/softness/opacity on top of R23's families,
  bold/italic, colour, outline, shadow, box and alignment
  (docs/TITLE_TYPOGRAPHY_R24_2026-11-30.md). Per-character styling and
  arbitrary installed-font selection are not offered.
  Unsupported glyphs are coded refusals. Analyzed Stabilize covers
  translation, rotation/zoom and perspective with camera-path smoothing and
  a crop budget (Linux-measured, lane F 2026-11-30); the Windows checks are
  the worker build with the regenerated patch, `tests/stabilize_media.py`
  and an interactive Analyze/Motion/Smoothness/Crop pass. Never-analyzed
  filters keep the R22 local translation (up to 96 output pixels).
- Physical audio/video latency, reference-monitor HDR and scene-linear
  compositing remain outside these checks. Cold complete-audio preparation has
  cache I/O/startup costs; `Preparing audio` is asynchronous rather than a promise
  of immediate first sound.

## Retained history and checkpoint completion

All replaced full documents and their exact bytes are preserved privately in
`build-windows/pro-native-edit-export-r19-2026-10-13/documentation-draft-5/history/`
for sanitized archival evidence. The accompanying bundle is
[the R19 archive](../archive/pro-native-edit-export-r19-2026-10-13.tar.gz) with
[its receipt](../archive/pro-native-edit-export-r19-2026-10-13.json). The
receipt records successful full member readback, published payload verification
and Git-index-equal source and documentation checks.
The receipt records the archive SHA; publication commit identity belongs to Git
history, avoiding a self-referential future commit hash.

Failed histories are preserved with their original scope: R18 fitted 4K has
5 omissions/0 repeats with its 106.7755 ms picture gap and 92.1211 ms previous
log step; R17 has 34 repeats despite a passing less-strict parser result; R16
has 8 omissions/14 repeats over 192.5197413 seconds. R15's suite exit 0 versus
original collector/wrapper exit 1 and separately recovered receipt remain
separate. Earlier failed builds, fixture preconditions, native Mute/tempo-tail
faults and diagnostic-only runs are not rewritten as accepted full suites.

The first same-target verifier receipt remains failed (SHA
`2caab9cbc6cd1583f949478e1e9133883be99b4d7e89c921c5af149821d9112e`): ffprobe
rejected `%+.21`. Separate helper4 fixes only `%+0.21`, retaining all numeric
thresholds; its fresh receipt 2 supplies the successful comparison above.
The tested core checkpoint has the scoped passes above, with its source,
documentation and sanitized evidence published together on `windows-native`.
Further professional features remain bounded by the practical limits above;
no universal footage, effects or physical A/V claim is made.
