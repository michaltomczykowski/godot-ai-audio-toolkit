"""Install the release ZIPs into a disposable project and call the editor through public MCP."""

import argparse
import hashlib
import itertools
import json
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
from zipfile import ZipFile


CORE_ZIP_SHA256 = "93b976b68df03352073d36c30b6daa593cdc42322cd10f6dacdec10d049ac9a0"
ROOT = Path(__file__).resolve().parents[1]
FOLDER = "godot_ai_audio_toolkit"


def free_ports():
    probes = [socket.socket() for _ in range(3)]
    try:
        for probe in probes:
            probe.bind(("127.0.0.1", 0))
        return [probe.getsockname()[1] for probe in probes]
    finally:
        for probe in probes:
            probe.close()


def main():
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument("--godot", type=Path, required=True)
    parser.add_argument(
        "--core-src", type=Path, required=True, help="Upstream checkout at v4.4.2"
    )
    parser.add_argument("--core-zip", type=Path, required=True)
    parser.add_argument("--addon-zip", type=Path, required=True)
    parser.add_argument("--addon-first", action="store_true")
    args = parser.parse_args()
    core = args.core_src.resolve()
    if hashlib.sha256(args.core_zip.read_bytes()).hexdigest() != CORE_ZIP_SHA256:
        raise ValueError(
            "Unexpected Godot AI archive, expected the official v4.4.2 ZIP"
        )
    scratch = Path(tempfile.mkdtemp(prefix="audio-toolkit-test-"))
    print("Evidence directory", scratch, flush=True)
    scratch = scratch.resolve()
    project = scratch / "project"
    project.mkdir()
    for artifact in (args.core_zip, args.addon_zip):
        with ZipFile(artifact) as archive:
            archive.extractall(project)
    for p in (
        project / "addons/godot_ai/plugin.cfg",
        project / "addons" / FOLDER / "plugin.cfg",
    ):
        if not p.is_file():
            raise ValueError(f"Missing packaged entry point {p}")
    fixture = runpy.run_path(str(ROOT / "tests" / "acceptance.py"))
    fixture["prepare"](project)
    cfg = project / "project.godot"
    cfg.write_text(
        'config_version=5\n[application]\nconfig/name="Addon acceptance"\nrun/main_scene="res://main.tscn"\n[rendering]\nrenderer/rendering_method="gl_compatibility"\n',
        encoding="utf8",
    )
    engine = scratch / ("godot.exe" if os.name == "nt" else "godot")
    shutil.copy2(args.godot.resolve(), engine)
    (scratch / "_sc_").touch()
    data = scratch / "editor_data"
    data.mkdir()
    http, ws, debugger = free_ports()
    (data / "editor_settings-4.7.tres").write_text(
        '[gd_resource type="EditorSettings" format=3]\n\n[resource]\n'
        f'godot_ai/v4_endpoint_ports = {{"http_port": {http}, "ws_port": {ws}}}\n'
        f"godot_ai_audio_toolkit/python_path = {json.dumps(sys.executable)}\n"
        f"network/debug/remote_port = {debugger}\n"
        "godot_ai/telemetry_enabled = false\ngodot_ai/auto_reconfigure_clients = false\n",
        encoding="utf8",
    )
    os.environ.update(
        LOCALAPPDATA=str(scratch / "local"),
        APPDATA=str(scratch / "roaming"),
        XDG_DATA_HOME=str(scratch / "local"),
        XDG_CONFIG_HOME=str(scratch / "roaming"),
        XDG_CACHE_HOME=str(scratch / "cache"),
        GODOT_AI_ALLOW_HEADLESS="1",
        GODOT_AI_DISABLE_TELEMETRY="true",
        MCP_SERVER_URL=f"http://127.0.0.1:{http}/mcp",
        PYTHONPATH=str(core / "src"),
    )
    os.environ.pop("GODOT_AI_CAPABILITY_DIR", None)
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME"):
        Path(os.environ[key]).mkdir(exist_ok=True)
    sys.path.insert(0, str(core / "src"))
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0

    def start(argv, label):
        with (scratch / (label + ".log")).open("w", encoding="utf8") as log:
            return subprocess.Popen(
                argv, stdout=log, stderr=subprocess.STDOUT, creationflags=flags
            )

    importer = start(
        [engine, "--headless", "--editor", "--import", "--path", project], "import"
    )
    try:
        if importer.wait(timeout=150) != 0:
            raise RuntimeError("Godot import failed")
    finally:
        if importer.poll() is None:
            importer.kill()
            importer.wait()
    enabled = ["res://addons/godot_ai/plugin.cfg", f"res://addons/{FOLDER}/plugin.cfg"]
    if args.addon_first:
        enabled.reverse()
    with cfg.open("a", encoding="utf8") as f:
        f.write(
            "\n[editor_plugins]\nenabled=PackedStringArray("
            + ", ".join(map(json.dumps, enabled))
            + ")\n"
        )
    helper = runpy.run_path(str(core / "script/ci-game-capture-smoke"))
    server = start(
        [
            sys.executable,
            "-m",
            "godot_ai",
            "--transport",
            "streamable-http",
            "--port",
            str(http),
            "--ws-port",
            str(ws),
        ],
        "server",
    )
    editor = None
    pin = None
    try:
        deadline = time.monotonic() + 110
        while time.monotonic() < deadline:
            if server.poll() is not None:
                raise RuntimeError("Backend exited")
            try:
                session = helper["_initialize_session"]()
                break
            except (OSError, urllib.error.URLError, RuntimeError):
                time.sleep(0.5)
        else:
            raise TimeoutError("Backend startup")
        seq = itertools.count(2)

        def call(name, params):
            return helper["_tool_call"](session, name, params, next(seq), timeout=60)

        editor = start(
            [engine, "--headless", "--editor", "--path", project, "res://main.tscn"],
            "editor",
        )
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            if editor.poll() is not None:
                raise RuntimeError("Editor exited")
            for row in call("session_manage", {"op": "list"}).get("sessions", []):
                if (
                    row["editor_pid"] == editor.pid
                    and Path(row["project_path"]).resolve() == project
                ):
                    pin = row["session_id"]
            if pin:
                state = call("editor_state", {"session_id": pin})
                if (
                    state.get("readiness") == "ready"
                    and state.get("current_scene") == "res://main.tscn"
                ):
                    break
            time.sleep(0.5)
        else:
            print("Expected editor", editor.pid, project, "reported sessions", call("session_manage", {"op": "list"}), flush=True)
            print((scratch / "editor.log").read_text(encoding="utf8", errors="replace")[-2200:], flush=True)
            raise TimeoutError("Could not verify editor PID, path, and readiness")

        def pinned(name, params):
            return call(name, {**params, "session_id": pin})

        def invoke(tool, params):
            return pinned(
                "custom_manage",
                {"op": "invoke", "params": {"tool_name": tool, "params": params}},
            )

        fixture["verify"](project, pinned, invoke)
        print("Verified", args.addon_zip.name, "in", pin, "PID", editor.pid, flush=True)
    finally:
        if editor is not None and editor.poll() is None and pin:
            try:
                call("editor_manage", {"op": "quit", "session_id": pin})
                editor.wait(timeout=12)
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                pass
        for proc in (editor, server):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=20)


if __name__ == "__main__":
    main()
