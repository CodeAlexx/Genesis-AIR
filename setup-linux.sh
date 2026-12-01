#!/bin/sh
# Clean-machine setup for Genesis AIR on Linux.
#
#   setup-linux.sh DIR [--ref REF] [--jobs N] [--stage STAGE] [--media FILE]
#
# Starts from fresh clones in DIR (which must be empty or absent unless a later --stage is
# resumed): Genesis AIR at REF (default main), the AIR toolchain at the commit pinned in
# air-sdk.conf, and the gcompose media worker at the commit pinned in windows/source-pins.json
# with the maintained windows/gcompose-windows.patch. It builds airc, the worker and Genesis,
# then runs tests/run_tests.py. Stages, in order: prereqs clone toolchain worker genesis test
# smoke (default: all but smoke). `smoke` runs the real-media worker check; it needs an OpenCL
# device and --media (a short video with sound).
#
# Nothing outside DIR is written except the HOME-level caches named in the summary (Cargo's
# crate registry). The AIR compiler cache is DIR/cache, and temporary files go to DIR/tmp.
# Repositories: GENESIS_REPO, AIR_REPO and WORKER_REPO override the GitHub URLs.
set -eu

usage() { sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[ $# -ge 1 ] || usage
DIR=$1; shift
REF=main; JOBS=4; STAGE=all; MEDIA=
while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF=$2; shift 2 ;;
    --jobs) JOBS=$2; shift 2 ;;
    --stage) STAGE=$2; shift 2 ;;
    --media) MEDIA=$2; shift 2 ;;
    *) usage ;;
  esac
done
GENESIS_REPO=${GENESIS_REPO:-https://github.com/CodeAlexx/Genesis-AIR.git}
AIR_REPO=${AIR_REPO:-https://github.com/CodeAlexx/AIR.git}
WORKER_REPO=${WORKER_REPO:-https://github.com/CodeAlexx/Genesis-.git}

mkdir -p "$DIR"
DIR=$(cd "$DIR" && pwd)
G=$DIR/Genesis-AIR; A=$DIR/AIR; W=$DIR/Genesis
export TMPDIR=$DIR/tmp XDG_CACHE_HOME=$DIR/cache
log() { printf '%s setup: %s\n' "$(date +%H:%M:%S)" "$*"; }
want() { [ "$STAGE" = all ] && [ "$1" != smoke ] || [ "$STAGE" = "$1" ]; }
fail() { printf 'setup: %s\n' "$*" >&2; exit 1; }

# A pinned commit, fetched alone (no history) into an empty repository.
fetch_commit() { # url commit dir
  git init -q "$3"
  git -C "$3" remote add origin "$1"
  git -C "$3" fetch -q --depth 1 origin "$2"
  git -C "$3" checkout -q --detach FETCH_HEAD
  [ "$(git -C "$3" rev-parse HEAD)" = "$2" ] || fail "$3 is not at $2"
}

if want prereqs; then
  log "checking prerequisites"
  missing=
  for c in git cmake ninja cc c++ python3 pkg-config cargo rustc ffmpeg ffprobe; do
    command -v "$c" >/dev/null 2>&1 || missing="$missing $c"
  done
  for m in libavformat libavcodec libswscale libswresample libavfilter libavutil; do
    pkg-config --exists "$m" 2>/dev/null || missing="$missing $m(dev)"
  done
  { [ -f /usr/include/CL/cl.h ] || [ -f /usr/local/cuda/include/CL/cl.h ]; } || missing="$missing OpenCL-headers"
  { ldconfig -p 2>/dev/null | grep -q 'libOpenCL\.so'; } || [ -e /usr/lib/x86_64-linux-gnu/libOpenCL.so ] || missing="$missing libOpenCL"
  python3 -c 'import PIL' 2>/dev/null || missing="$missing python3-PIL"
  if [ -n "$missing" ]; then
    printf 'setup: missing:%s\n' "$missing" >&2
    printf 'Debian/Ubuntu: sudo apt install git cmake ninja-build build-essential python3 python3-pil pkg-config cargo ffmpeg libavformat-dev libavcodec-dev libswscale-dev libswresample-dev libavfilter-dev libavutil-dev opencl-headers ocl-icd-opencl-dev\n' >&2
    exit 1
  fi
  printf '  %s\n' "$(git --version)" "$(cmake --version | head -1)" "ninja $(ninja --version)" \
    "$(cc --version | head -1)" "$(python3 --version)" "$(rustc --version)" "$(cargo --version)" \
    "$(ffmpeg -hide_banner -version | head -1)" "libavcodec $(pkg-config --modversion libavcodec)"
fi

if want clone; then
  [ -z "$(ls -A "$DIR" 2>/dev/null)" ] || fail "$DIR is not empty; use an empty directory for a clean setup"
  mkdir -p "$TMPDIR" "$XDG_CACHE_HOME"
  log "cloning Genesis AIR ($REF)"
  git clone -q "$GENESIS_REPO" "$G"
  git -C "$G" checkout -q "$REF"
  # shellcheck disable=SC1091
  SDK_COMMIT=$(sed -n 's/^AIR_SDK_COMMIT=//p' "$G/air-sdk.conf")
  WORKER_COMMIT=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["worker"])' "$G/windows/source-pins.json")
  log "fetching AIR $SDK_COMMIT"
  fetch_commit "$AIR_REPO" "$SDK_COMMIT" "$A"
  log "fetching the gcompose worker $WORKER_COMMIT"
  fetch_commit "$WORKER_REPO" "$WORKER_COMMIT" "$W"
  git -C "$W" apply "$G/windows/gcompose-windows.patch"
  printf 'genesis=%s\nair=%s\nworker=%s (+ windows/gcompose-windows.patch)\n' \
    "$(git -C "$G" rev-parse HEAD)" "$SDK_COMMIT" "$WORKER_COMMIT" > "$DIR/pins.txt"
  cat "$DIR/pins.txt"
fi
[ "$STAGE" = prereqs ] || mkdir -p "$TMPDIR" "$XDG_CACHE_HOME"

if want toolchain; then
  log "building airc (ninja -j$JOBS)"
  cmake -S "$A" -B "$A/build" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_DISABLE_FIND_PACKAGE_CUDAToolkit=TRUE > "$DIR/toolchain-configure.log" 2>&1 \
    || { tail -20 "$DIR/toolchain-configure.log" >&2; fail "AIR configure failed ($DIR/toolchain-configure.log)"; }
  ninja -C "$A/build" -j "$JOBS" airc > "$DIR/toolchain-build.log" 2>&1 \
    || { tail -20 "$DIR/toolchain-build.log" >&2; fail "airc build failed ($DIR/toolchain-build.log)"; }
  "$A/build/bin/airc" --version 2>/dev/null | head -1 || true
fi

if want worker; then
  log "building the gcompose worker"
  (cd "$W" && CARGO_TARGET_DIR="$W/target" cargo build --release -p gcompose -j "$JOBS") > "$DIR/worker-build.log" 2>&1 \
    || { tail -20 "$DIR/worker-build.log" >&2; fail "worker build failed ($DIR/worker-build.log)"; }
  ls -l "$W/target/release/gcompose"
fi

if want genesis; then
  log "building Genesis AIR"
  (cd "$G" && AIR_SDK="$A" AIR_TOOLCHAIN="$A" AIR_HOME="$A" AIRC="$A/build/bin/airc" ./build.sh) > "$DIR/genesis-build.log" 2>&1 \
    || { tail -20 "$DIR/genesis-build.log" >&2; fail "Genesis build failed ($DIR/genesis-build.log)"; }
  ls -l "$G/build/genesis-air"
  cat > "$DIR/genesis-env.sh" <<EOF
# Source this to run the Genesis AIR built by setup-linux.sh.
export AIR_HOME="$A" AIR_STDLIB="$A/stdlib" AIRC="$A/build/bin/airc" XDG_CACHE_HOME="$XDG_CACHE_HOME"
export GENESIS_GCOMPOSE="$W/target/release/gcompose"
export PATH="$G/build:\$PATH"
EOF
fi

if want test; then
  log "running tests/run_tests.py"
  if (cd "$G" && python3 tests/run_tests.py --airc "$A/build/bin/airc" --stdlib "$A/stdlib" --binary build/genesis-air) \
    > "$DIR/run_tests.log" 2>&1; then status=0; else status=$?; fi
  sed -n '2,$p' "$DIR/run_tests.log" | tail -40
  [ "$status" -eq 0 ] || fail "run_tests.py exited $status ($DIR/run_tests.log)"
fi

if [ "$STAGE" = smoke ]; then
  [ -n "$MEDIA" ] || fail "--stage smoke needs --media FILE (a short video with sound)"
  log "real-media worker smoke"
  # run_tests.py's gcompose_smoke alone: probe, program preview and MP4 export through the worker.
  if (cd "$G" && python3 -c 'import sys; from pathlib import Path; sys.path.insert(0, "tests"); import run_tests as t
t.gcompose_smoke(Path(sys.argv[1]), Path("build/genesis-air"), Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
print("smoke passed")' "$A/build/bin/airc" "$A/stdlib" "$W/target/release/gcompose" "$MEDIA") > "$DIR/smoke.log" 2>&1
  then status=0; else status=$?; fi
  tail -20 "$DIR/smoke.log"
  [ "$status" -eq 0 ] || fail "smoke exited $status ($DIR/smoke.log)"
fi

log "done. HOME-level caches used: Cargo registry ($HOME/.cargo/registry: cc, pkg-config crates). Everything else is in $DIR."
