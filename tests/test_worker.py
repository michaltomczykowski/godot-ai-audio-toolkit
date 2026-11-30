"""Exercise the installed worker with the same JSON protocol used by the editor."""

import base64
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import wave

import pytest


ENTRY = (
    Path(__file__).resolve().parents[1]
    / "addons/godot_ai_audio_toolkit/audio_worker.py"
)


def call(root, op, **params):
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(ENTRY)],
        input=json.dumps({"project_root": str(root), "op": op, "params": params}),
        text=True,
        capture_output=True,
        timeout=15,
        check=True,
    )
    return json.loads(proc.stdout)


@pytest.fixture
def project(tmp_path):
    (tmp_path / "project.godot").write_text("config_version=5\n", encoding="utf8")
    with wave.open(str(tmp_path / "source.wav"), "wb") as sample:
        sample.setparams((2, 2, 100, 0, "NONE", ""))
        sample.writeframes(b"\0\0\1\0" * 600)
    return tmp_path


def test_concurrent_wav_publication_preserves_winning_file(project):
    args = dict(
        source_path="res://source.wav",
        path="res://clip.wav",
        start_seconds=1,
        end_seconds=2,
    )
    original = (project / "source.wav").read_bytes()
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: call(project, "wav_clip", **args), range(2)))
    assert sum("data" in result for result in results) == 1, results
    assert [r["error"]["data"]["reason"] for r in results if "error" in r] == [
        "destination_exists"
    ]
    with wave.open(str(project / "clip.wav")) as clip:
        assert (clip.getnframes(), clip.getnchannels()) == (100, 2)
        assert clip.readframes(100) == b"\0\0\1\0" * 100
    assert (project / "source.wav").read_bytes() == original
    assert sorted(p.name for p in project.iterdir()) == [
        "clip.wav",
        "project.godot",
        "source.wav",
    ]


def test_read_only_analysis_and_occupied_score(project):
    body = b'[gd_resource type="AudioStreamInteractive" format=3]\n[resource]\n'
    original = hashlib.sha256((project / "source.wav").read_bytes()).digest()
    result = call(project, "wav_loop_find", source_path="res://source.wav", max_candidates=3.0)
    assert "data" in result, result
    assert result["data"]["candidates"] == []
    assert hashlib.sha256((project / "source.wav").read_bytes()).digest() == original
    args = dict(path="res://score.tres", content_base64=base64.b64encode(body).decode())
    assert "data" in call(project, "publish_score", **args)
    assert (project / "score.tres").read_bytes() == body
    assert (
        call(project, "publish_score", **args)["error"]["data"]["reason"]
        == "destination_exists"
    )


def test_refuses_link_to_inside_project(project):
    target = project / "real"
    target.mkdir()
    (project / "source.wav").rename(target / "source.wav")
    alias = project / "alias"
    if sys.platform == "win32":
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias), str(target)],
            check=True,
            capture_output=True,
        )
    else:
        alias.symlink_to(target, target_is_directory=True)
    assert "error" in call(
        project, "wav_loop_find", source_path="res://alias/source.wav"
    )
    result = call(
        project,
        "wav_clip",
        source_path="res://real/source.wav",
        path="res://alias/clip.wav",
        start_seconds=0,
        end_seconds=1,
    )
    assert "error" in result and not (target / "clip.wav").exists()
