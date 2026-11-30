# Godot AI Audio Toolkit

Edit WAV clips, find candidate loop points, and build adaptive music that a Godot audio player can switch during playback.

## Install

1. Install [Godot AI v4.4.2](https://github.com/hi-godot/godot-ai/releases/tag/v4.4.2) in a Godot 4.7.2 project.
2. Install Python 3.11–3.14 on the editor's machine. The audio worker uses the standard library. If automatic detection fails, set `godot_ai_audio_toolkit/python_path` in the editor settings to the Python executable.
3. Download `godot-ai-audio-toolkit.zip` from [Releases](https://github.com/michaltomczykowski/godot-ai-audio-toolkit/releases), verify its adjacent SHA-256 file and extract it at the project root. Enable **Godot AI** and **Godot AI Audio Toolkit** under **Project → Project Settings → Plugins**.
4. Connect to the editor and call `custom_manage(op="list", session_id=...)`. Each command below is invoked using `custom_manage(op="invoke", params={"tool_name": name, "params": options}, session_id=...)`.

To uninstall, disable the toolkit and delete `addons/godot_ai_audio_toolkit`. Exported WAV and music resources are project assets that continue to work in stock Godot.

## Cut and fade a WAV

Generate the sample with `python examples/generate_ambience.py /path/to/project/ambience.wav`. In the tool call, use paths relative to that project:

```python
custom_manage(op="invoke", params={
    "tool_name": "wav_clip",
    "params": {"source_path": "res://ambience.wav", "path": "res://intro.wav",
               "start_seconds": 1, "end_seconds": 2,
               "fade_in_seconds": 0.1, "fade_out_seconds": 0.1}
})
```

The source must be an uncompressed mono or stereo PCM16 RIFF WAV. The worker also recognizes compatible WAVE_FORMAT_EXTENSIBLE PCM16 input. Times select a half-open interval, rounded to the nearest source frame with ties up. The output retains the source rate and channels, and the optional fades apply the same gain to both channels. Overlapping fades are refused. The output must be a fresh WAV in an existing project directory. File creation is outside editor undo. Keep a copy of any asset you intend to replace manually.

## Find a loop

```python
custom_manage(op="invoke", params={
    "tool_name": "wav_loop_find",
    "params": {"source_path": "res://ambience.wav", "min_loop_seconds": 0.5,
               "max_candidates": 3}
})
```

Use optional `start_seconds` and `end_seconds` to restrict the search. The worker examines up to 64 MiB of selected PCM and returns up to ten ranked candidates. Lower `seam_error` means closer waveform continuity at the seam. The source-frame interval excludes the end frame. Audition a candidate using your project's import settings and playback rate. Silence, a constant signal, or a range shorter than the requested minimum may yield no candidates. Analysis preserves the WAV and its import settings.

## Author adaptive music

Use `audio_music_create` to author a score, `audio_music_get` to inspect its stored clips and transitions, and `audio_music_switch` to request a clip change on the current player. [Music authoring reference](docs/music.md)

## Development

Run `python -m pytest tests` for worker regressions and `python tools/package.py` for the install ZIP. Packaged tests invoke the public editor tools through Godot AI. This addon adapts [WAV editing](https://github.com/hi-godot/godot-ai/pull/1267), [loop analysis](https://github.com/hi-godot/godot-ai/pull/1268), and the advanced authoring portion of [adaptive music](https://github.com/hi-godot/godot-ai/pull/1269). [MIT license](LICENSE)
