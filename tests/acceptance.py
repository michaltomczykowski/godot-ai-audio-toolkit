"""Exercise discovery, DSP and fresh-file refusal through the editor plugin."""

from pathlib import Path
import runpy
import time
import wave


def prepare(project):
    (project / "main.tscn").write_text(
        '[gd_scene format=3]\n[node name="Studio" type="Node"]\n', encoding="utf8"
    )
    demo = Path(__file__).resolve().parents[1] / "examples/generate_ambience.py"
    runpy.run_path(str(demo))["generate"](project / "ambience.wav")


def verify(project, pinned, invoke):
    expected = {
        "wav_clip",
        "wav_loop_find",
        "audio_music_create",
        "audio_music_get",
        "audio_music_switch",
    }
    for _ in range(60):
        listing = pinned("custom_manage", {"op": "list"})
        if expected <= {tool["name"] for tool in listing.get("tools", [])}:
            break
        time.sleep(0.25)
    else:
        raise AssertionError(listing)
    before = (project / "ambience.wav").read_bytes()
    candidates = invoke(
        "wav_loop_find", {"source_path": "res://ambience.wav", "max_candidates": 3}
    )
    assert len(candidates.get("candidates", [])) == 3, candidates
    params = {
        "source_path": "res://ambience.wav",
        "path": "res://clip.wav",
        "start_seconds": 1,
        "end_seconds": 2,
        "fade_in_seconds": 0.1,
        "fade_out_seconds": 0.1,
    }
    clip = invoke("wav_clip", params)
    assert clip.get("frame_count") == 8000 and clip["fade_in_frames"] == 800, clip
    with wave.open(str(project / "clip.wav")) as audio:
        assert audio.getnchannels() == 2 and audio.getnframes() == 8000
        assert audio.readframes(1) == bytes(4)
        audio.setpos(7999)
        assert audio.readframes(1) == bytes(4)
    occupied = invoke("wav_clip", params)
    assert "error" in occupied, occupied
    assert (project / "ambience.wav").read_bytes() == before
