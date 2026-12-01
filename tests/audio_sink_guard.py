"""Linux harnesses that can make Genesis play sound only ever play into a private null sink.

Genesis plays through AIR std.media.pcm_output, which honours AIR_PCM_OUTPUT_DEVICE exactly
(it refuses, while its stream is still corked, when the server would play anywhere else).
A Linux harness that presses Play, scrubs, runs profile-playback or opens the device calls
`playback_sink(private)` and runs its children with `child_env(env, sink)`:

- private=True creates a lingering PipeWire null sink with a unique name and destroys it on
  exit (the run-null-sink pattern);
- otherwise AIR_PCM_OUTPUT_DEVICE must already name an existing null sink, or the harness
  refuses to start ([GA_TEST_AUDIO_SINK]) before launching anything.

Windows harnesses keep the real device (no change). Children get no session bus or Wayland
display; they reach the sound server only through its socket (PULSE_SERVER).
"""
import contextlib
import json
import os
import subprocess
import uuid
from pathlib import Path


class SinkRefused(SystemExit):
    pass


def _refuse(detail):
    raise SinkRefused(f"[GA_TEST_AUDIO_SINK] Refusing to play: {detail}")


def _nodes():
    done = subprocess.run(["pw-dump"], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        _refuse("cannot inspect PipeWire (pw-dump)")
    return json.loads(done.stdout)


def null_sink_exists(name):
    for item in _nodes():
        props = (item.get("info") or {}).get("props") or {}
        if (item.get("type", "").endswith("Node") and props.get("node.name") == name and
                props.get("factory.name") == "support.null-audio-sink" and props.get("media.class") == "Audio/Sink"):
            return True
    return False


def _node_id(name):
    for item in _nodes():
        props = (item.get("info") or {}).get("props") or {}
        if item.get("type", "").endswith("Node") and props.get("node.name") == name:
            return item["id"]
    return None


@contextlib.contextmanager
def playback_sink(private):
    """Yields the null sink name to play into (None on Windows)."""
    if os.name == "nt":
        yield None
        return
    if private:
        name = "genesis_test_" + uuid.uuid4().hex[:12]
        created = subprocess.run(["pw-cli", "create-node", "adapter",
                                  "{ factory.name=support.null-audio-sink node.name=" + name +
                                  " node.description=\"Genesis test\" media.class=Audio/Sink object.linger=true"
                                  " audio.position=[FL FR] audio.rate=48000 priority.session=0 priority.driver=0 }"],
                                 capture_output=True, text=True, timeout=30)
        node = None
        for _ in range(50):
            node = _node_id(name)
            if node is not None:
                break
            subprocess.run(["sleep", "0.1"])
        if created.returncode != 0 or node is None or not null_sink_exists(name):
            if node is not None:
                subprocess.run(["pw-cli", "destroy", str(node)], capture_output=True, timeout=30)
            _refuse("could not create a private null sink")
        try:
            yield name
        finally:
            subprocess.run(["pw-cli", "destroy", str(node)], capture_output=True, timeout=30)
        return
    name = os.environ.get("AIR_PCM_OUTPUT_DEVICE", "")
    if not name:
        _refuse("set AIR_PCM_OUTPUT_DEVICE to a private null sink, or pass --private-sink")
    if not null_sink_exists(name):
        _refuse(f"AIR_PCM_OUTPUT_DEVICE={name} is not an existing PipeWire null sink")
    yield name


def child_env(env, sink):
    """The environment for a process that may play: the sink, the sound server socket only."""
    if sink is None:
        return env
    env = dict(env)
    for name in ("WAYLAND_DISPLAY", "DBUS_STARTER_ADDRESS", "DBUS_STARTER_BUS_TYPE"):
        env.pop(name, None)
    runtime = env.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + str(Path(runtime) / "genesis-test-no-bus")
    env["PULSE_SERVER"] = "unix:" + str(Path(runtime) / "pulse" / "native")
    env["AIR_PCM_OUTPUT_DEVICE"] = sink
    return env
