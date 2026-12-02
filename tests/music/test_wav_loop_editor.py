"""Exercise WAV loop analysis, import and playback in fresh Godot processes."""

from __future__ import annotations


import base64
import math
import shutil
import struct
import wave
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

import pytest

from ._native_mcp_editor import _backend, _editor, _isolate_editor, _receipt
from ._release_fixture import godot_bin_or_skip, install_addons

SCENE = "res://loop.tscn"
PLAYER = "/Loop/Player"
SOURCE = "res://loop.wav"
RATE = 8000
FIXTURE_PERIOD = 600


def _write_project(project: Path, http_port: int, ws_port: int) -> None:
    install_addons(project)
    bootstrap = project / "addons/loop_probe"
    bootstrap.mkdir()
    (bootstrap / "plugin.cfg").write_text(
        '[plugin]\nname="WAV loop test"\nscript="capture.gd"\n', encoding="utf-8"
    )
    shutil.copyfile(
        Path(__file__).with_name("_wav_loop_capture.gd"), bootstrap / "capture.gd"
    )
    (project / "loop.tscn").write_text(
        '[gd_scene format=3]\n[node name="Loop" type="Node"]\n'
        '[node name="Player" type="AudioStreamPlayer" parent="."]\n',
        encoding="utf-8",
    )
    (project / ".loop-test").mkdir()
    (project / "project.godot").write_text(
        'config_version=5\n[application]\nconfig/name="WAV loop regression"\n'
        '[editor_plugins]\nenabled=PackedStringArray("res://addons/loop_probe/plugin.cfg")\n'
        f"[loop_test]\nhttp_port={http_port}\nws_port={ws_port}\n"
        f"[audio]\ndriver/mix_rate={RATE}\n",
        encoding="utf-8",
    )


async def test_wav_loop_analysis_reimports_and_plays_both_channels(
    tmp_path, monkeypatch
):
    godot = godot_bin_or_skip()
    _isolate_editor(monkeypatch, tmp_path / "editor-profile", godot)
    project = tmp_path / "project"
    # Slight drift distinguishes adjacent periods while keeping useful seams.
    samples = [
        (
            8000 + round(7000 * math.sin(math.tau * frame / FIXTURE_PERIOD)) + frame,
            -8000
            + round(4500 * math.cos(2 * math.tau * frame / FIXTURE_PERIOD))
            - frame,
        )
        for frame in range(2201)
    ]
    async with _backend() as (client, http_port, ws_port):
        _write_project(project, http_port, ws_port)
        wav = project / "loop.wav"
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
            stream.writeframes(
                b"".join(struct.pack("<hh", *frame) for frame in samples)
            )
        original = wav.read_bytes()
        sidecar = project / "loop.wav.import"
        async with _editor(client, godot, project, tmp_path / "analysis.log") as (
            tool,
            initial,
        ):
            assert (await tool("filesystem_manage", op="scan", params={}))[
                "scan_completed"
            ]
            import_before = sidecar.read_bytes()
            (imported_wav,) = (project / ".godot/imported").glob("loop.wav-*.sample")
            imported_before = imported_wav.read_bytes()
            wide = await tool(
                "custom_manage",
                op="invoke",
                params={
                    "tool_name": "wav_loop_find",
                    "params": {
                        "source_path": SOURCE,
                        "min_loop_seconds": 0.05,
                        "max_candidates": 3,
                    },
                },
            )
            assert wide["source_path"] == SOURCE and wide["sample_rate"] == RATE, wide
            assert wide["channels"] == 2 and len(wide["candidates"]) == 3, wide
            bounds = [
                (item["start_frame"], item["end_frame"]) for item in wide["candidates"]
            ]
            assert all(type(frame) is int for pair in bounds for frame in pair)
            assert len(set(bounds)) == 3, wide
            start, end = bounds[0]
            assert 0 < start < end < len(samples), wide
            period = end - start
            assert wide["candidates"][0]["frame_count"] == period
            assert (
                wav.read_bytes() == original and sidecar.read_bytes() == import_before
            )
            assert imported_wav.read_bytes() == imported_before
            description = await tool(
                "filesystem_manage", op="import_get", params={"path": SOURCE}
            )
            assert (
                description["importer"] == "wav" and description["import_valid"] is True
            ), description

            # This interior fixture wraps to begin+1 after emitting end in
            # Godot's native PCM mixer. A mix block boundary can behave differently.
            options = {
                "edit/loop_mode": 2,
                "edit/loop_begin": start - 1,
                "edit/loop_end": end - 1,
                "compress/mode": 0,
                "edit/trim": False,
                "edit/normalize": False,
                "force/max_rate": False,
                "force/mono": False,
                "force/8_bit": False,
            }
            edited = await tool(
                "filesystem_manage",
                op="import_set",
                params={
                    "path": SOURCE,
                    "options": options,
                    "expected_revision": description["revision"],
                },
            )
            assert edited["settings_committed"] and edited["import_succeeded"], edited
            assert edited["revision"] != description["revision"], edited
            assert (await tool("scene_open", path=SCENE))["switched"]
            assignment = await tool(
                "audio_manage",
                op="player_set_stream",
                params={"player_path": PLAYER, "stream_path": SOURCE},
            )
            assert assignment["stream_path"] == SOURCE, assignment
            assert (await tool("scene_save"))["path"] == SCENE
            scene_bytes = (project / "loop.tscn").read_bytes()

        # The native resampler has two startup history frames. The fixture
        # then expects two full rounds and the beginning of the next round.
        expected = (
            [(0, 0)] * 2
            + samples[:end]
            + samples[start:end] * 2
            + samples[start : start + 16]
        )
        marker = project / ".loop-test/capture.request"
        async with _editor(client, godot, project, tmp_path / "playback.log") as (
            tool,
            fresh,
        ):
            assert (
                fresh["editor_pid"] != initial["editor_pid"]
                and fresh["session_id"] != initial["session_id"]
            )
            reopened = await tool(
                "filesystem_manage", op="import_get", params={"path": SOURCE}
            )
            assert (
                reopened["revision"] == edited["revision"]
                and reopened["import_valid"] is True
            ), reopened
            assert all(
                reopened["options"][key] == value for key, value in options.items()
            ), reopened
            await tool("scene_open", path=SCENE)
            marker.write_text(str(len(expected)), encoding="utf-8")
            receipt = await _receipt(project / ".loop-test/capture.json")
            assert receipt["scene"] == SCENE and receipt["source"] == SOURCE
            assert (project / "loop.tscn").read_bytes() == scene_bytes
            assert receipt["pid"] == fresh["editor_pid"]
            assert receipt["stereo"] and receipt["playing"] and receipt["format"] == 1
            assert receipt["sample_rate"] == receipt["mixer_rate"] == RATE
            assert (
                receipt["loop_mode"],
                receipt["loop_begin"],
                receipt["loop_end"],
            ) == (
                1,
                start - 1,
                end - 1,
            )
            observed = list(
                struct.iter_unpack(
                    "<hh", base64.b64decode(receipt["pcm"], validate=True)
                )
            )
            assert observed == expected
            print(
                f"Godot {fresh['godot_version']} "
                f"{initial['session_id']} (PID {initial['editor_pid']}) -> "
                f"{fresh['session_id']} (PID {fresh['editor_pid']})"
            )
            print(
                f"Candidate bounds {bounds}, imported {start - 1}/{end - 1}, {len(observed)} frames"
            )
            for offset in (2 + end, 2 + end + period, 2 + end + 2 * period):
                print(
                    f"Wrap at captured frame {offset}, {end - 1} -> {start}: "
                    f"{observed[offset - 1]} -> {observed[offset]}"
                )
    assert wav.read_bytes() == original


@pytest.mark.parametrize("channels", [1, 2], ids=["mono", "stereo"])
async def test_cut_and_fade_reopens_with_expected_pcm(tmp_path, monkeypatch, channels):
    godot = godot_bin_or_skip()
    _isolate_editor(monkeypatch, tmp_path / "editor-profile", godot)
    project = tmp_path / "project"
    destination = "res://clip.wav"
    layout = struct.Struct("<" + "h" * channels)
    samples = [
        (1000 + (frame * 23) % 5000, -1800 - (frame * 29) % 4000)[:channels]
        for frame in range(1600)
    ]
    async with _backend() as (client, http_port, ws_port):
        _write_project(project, http_port, ws_port)
        wav = project / "loop.wav"
        with wave.open(str(wav), "wb") as stream:
            stream.setparams((channels, 2, RATE, 0, "NONE", "not compressed"))
            stream.writeframes(b"".join(layout.pack(*frame) for frame in samples))
        original = wav.read_bytes()
        async with _editor(client, godot, project, tmp_path / "clip.log") as (
            tool,
            first,
        ):
            exported = await tool(
                "custom_manage",
                op="invoke",
                params={
                    "tool_name": "wav_clip",
                    "params": {
                        "path": destination,
                        "source_path": SOURCE,
                        "start_seconds": 0.0100625,
                        "end_seconds": 0.1,
                        "fade_in_seconds": 0.0005,
                        "fade_out_seconds": 0.000125,
                    },
                },
            )
            # 80.5 rounds up to frame 81. A four-frame fade spans both gain
            # endpoints, and a one-frame fade silences only the final frame.
            assert exported["start_frame"] == 81 and exported["end_frame"] == 800, (
                exported
            )
            assert exported["fade_in_frames"] == 4 and exported["fade_out_frames"] == 1
            assert (
                type(exported["frame_count"]) is int and exported["frame_count"] == 719
            )
            expected = samples[81:800]
            for i in range(4):
                expected[i] = tuple(
                    int(
                        (Decimal(sample * i) / 3).quantize(
                            Decimal(1), rounding=ROUND_HALF_UP
                        )
                    )
                    for sample in expected[i]
                )
            expected[-1] = (0,) * channels
            with wave.open(str(project / "clip.wav")) as audio:
                assert audio.getparams()[:4] == (channels, 2, RATE, len(expected))
                assert (
                    list(layout.iter_unpack(audio.readframes(len(expected))))
                    == expected
                )

            assert (await tool("filesystem_manage", op="scan", params={}))[
                "scan_completed"
            ]
            imported = await tool(
                "filesystem_manage", op="import_get", params={"path": destination}
            )
            saved = await tool(
                "filesystem_manage",
                op="import_set",
                params={
                    "path": destination,
                    "expected_revision": imported["revision"],
                    "options": {"compress/mode": 0},
                    "reimport": True,
                },
            )
            assert saved["import_succeeded"], saved
            await tool("scene_open", path=SCENE)
            assigned = await tool(
                "audio_manage",
                op="player_set_stream",
                params={"player_path": PLAYER, "stream_path": destination},
            )
            assert assigned["stream_path"] == destination
            assert (await tool("scene_save"))["path"] == SCENE

        async with _editor(client, godot, project, tmp_path / "reopen.log") as (
            tool,
            fresh,
        ):
            assert (
                fresh["editor_pid"] != first["editor_pid"]
                and fresh["session_id"] != first["session_id"]
            )
            await tool("scene_open", path=SCENE)
            # Capture before the non-looping resampler's end padding. The
            # on-disk oracle above checks every frame, including the last fade.
            playback_frames = 700
            (project / ".loop-test/capture.request").write_text(
                str(2 + playback_frames), encoding="utf-8"
            )
            receipt = await _receipt(project / ".loop-test/capture.json")
            assert (
                receipt["pid"] == fresh["editor_pid"]
                and receipt["source"] == destination
            )
            assert receipt["format"] == 1 and receipt["stereo"] == (channels == 2)
            observed = list(
                struct.iter_unpack(
                    "<hh", base64.b64decode(receipt["pcm"], validate=True)
                )
            )
            stereo = (
                expected if channels == 2 else [(mono, mono) for (mono,) in expected]
            )
            assert observed == [(0, 0)] * 2 + stereo[:playback_frames]
            print(
                f"{channels}-channel export: {len(expected)} file frames, {playback_frames} native playback frames"
            )
        assert wav.read_bytes() == original
