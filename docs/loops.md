# Apply and audition a WAV loop

`wav_loop_find` returns positions in the original WAV. Each interval includes `start_frame` and excludes `end_frame`. Pick an interval by its sound and duration. Lower `seam_error` indicates a closer waveform match across the boundary.

For Godot 4.7.2, use a conventional mono or stereo PCM16 WAV. If your source uses the WAVE_FORMAT_EXTENSIBLE header, the finder can analyze its PCM16 data. For playback, re-save a conventional PCM16 copy and run the finder on that copy. Import settings apply to every scene that uses the file, so use a separate copy when you want a loop in only one scene.

In the following MCP calls, `pin` is the editor session ID and `candidate` is one entry from the finder's `candidates` array. Read the current revision before applying the forward-loop settings. The uncompressed import keeps the source's rate, channels and amplitude.

```python
path = "res://ambience.wav"
settings = filesystem_manage(op="import_get", params={"path": path}, session_id=pin)
changed = filesystem_manage(op="import_set", params={
    "path": path,
    "expected_revision": settings["revision"],
    "options": {
        "edit/loop_mode": 2,
        "edit/loop_begin": candidate["start_frame"],
        "edit/loop_end": candidate["end_frame"],
        "edit/trim": False, "edit/normalize": False,
        "force/max_rate": False, "force/mono": False, "force/8_bit": False,
        "compress/mode": 0,
    },
    "reimport": True,
}, session_id=pin)
```

Check `changed["settings_committed"]` and `changed["import_succeeded"]`. In your open scene, assign the WAV to an existing player, save the scene, and listen across several wraps.

```python
player = "/Main/Player"
audio_manage(op="player_set_stream", params={"player_path": player, "stream_path": path}, session_id=pin)
scene_save(session_id=pin)
audio_manage(op="play", params={"player_path": player}, session_id=pin)
audio_manage(op="stop", params={"player_path": player}, session_id=pin)
```

The Godot 4.7.2 forward PCM mixer can shift a wrap by one frame depending on buffer alignment. In the 8 kHz stereo test, import points 55 and 648 replayed the interval `[56, 649)`. For an interval that ends at EOF, begin with `edit/loop_end = end_frame - 1`. Re-read the current revision before making an adjustment. A seam at the very first or last frame may need to move inward. [Godot 4.7.2 WAV mixer](https://github.com/godotengine/godot/blob/4.7.2-stable/scene/resources/audio_stream_wav.cpp#L286-L322)
