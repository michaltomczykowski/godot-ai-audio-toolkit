"""Disable the toolkit while a real, identified WAV worker is still in flight."""

import asyncio
import shutil
import wave
from pathlib import Path

import psutil
import pytest
from fastmcp.exceptions import ToolError

from ._native_mcp_editor import _backend, _editor, _isolate_editor, _receipt
from ._release_fixture import godot_bin_or_skip, install_addons


@pytest.mark.asyncio
async def test_disable_stops_owned_worker_and_allows_reenable(tmp_path, monkeypatch):
    godot = godot_bin_or_skip()
    _isolate_editor(monkeypatch, tmp_path / "profile", godot)
    project = tmp_path / "project"
    install_addons(project)
    probe = project / "addons/worker_probe"
    probe.mkdir()
    shutil.copyfile(Path(__file__).with_name("worker_probe.gd"), probe / "driver.gd")
    (probe / "plugin.cfg").write_text(
        '[plugin]\nname="Worker lifecycle probe"\nscript="driver.gd"\n'
    )
    # Long enough to observe the real decoder before it completes. Write once,
    # outside the capture window, without allocating the whole test WAV.
    # Loop discovery reads source PCM directly. Exclude this large, synthetic
    # asset from the editor importer so it cannot delay the lifecycle exercise.
    samples = project / "worker_samples"
    samples.mkdir()
    (samples / ".gdignore").touch()
    with wave.open(str(samples / "long.wav"), "wb") as wav:
        wav.setparams((1, 2, 48000, 0, "NONE", "uncompressed"))
        block = bytes(256 * 1024)
        for _ in range(128):
            wav.writeframesraw(block)
    async with _backend() as (client, http, ws):
        (project / "project.godot").write_text(
            'config_version=5\n[application]\nconfig/name="Worker lifecycle"\n'
            '[editor_plugins]\nenabled=PackedStringArray("res://addons/worker_probe/plugin.cfg")\n'
            f"[worker_probe]\nhttp={http}\nws={ws}\n"
        )
        async with _editor(client, godot, project, tmp_path / "worker.log") as (
            tool,
            session,
        ):
            await tool("filesystem_manage", op="scan", params={})
            parent = psutil.Process(session["editor_pid"])
            request = asyncio.create_task(
                tool(
                    "custom_manage",
                    op="invoke",
                    params={
                        "tool_name": "wav_loop_find",
                        "params": {"source_path": "res://worker_samples/long.wav"},
                    },
                )
            )
            async with asyncio.timeout(12):
                while True:
                    candidates = []
                    for child in parent.children():
                        try:
                            if any(
                                Path(a).name == "audio_worker.py"
                                for a in child.cmdline()
                            ):
                                candidates.append(child)
                        except psutil.NoSuchProcess:
                            continue
                    if candidates:
                        (worker,) = candidates
                        break
                    assert not request.done(), (
                        "WAV analysis ended before the test observed its worker"
                    )
                    await asyncio.sleep(0.005)
            # Suspend only the fixture editor's identified child. This makes the
            # in-flight state deterministic while the test disables the addon.
            worker.suspend()
            try:
                (project / ".disable-request").touch()
                assert (await _receipt(project / ".disable-ack"))["pid"] == session[
                    "editor_pid"
                ]
                with pytest.raises(ToolError):
                    await asyncio.wait_for(request, 8)
                async with asyncio.timeout(5):
                    while (
                        worker.is_running() and worker.status() != psutil.STATUS_ZOMBIE
                    ):
                        await asyncio.sleep(0.02)
            finally:
                if worker.is_running() and worker.status() != psutil.STATUS_ZOMBIE:
                    worker.resume()
            (project / ".enable-request").touch()
            assert (await _receipt(project / ".enable-ack"))["pid"] == session[
                "editor_pid"
            ]
            # A fresh read reaches the actual worker and returns the file error.
            with pytest.raises(ToolError, match="(?i)WAV|source"):
                await tool(
                    "custom_manage",
                    op="invoke",
                    params={
                        "tool_name": "wav_loop_find",
                        "params": {"source_path": "res://absent.wav"},
                    },
                )
