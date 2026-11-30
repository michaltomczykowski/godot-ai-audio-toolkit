# Adaptive music

Discover the tools with `custom_manage(op="list")`. To read a saved score, use
`custom_manage(op="invoke", params={"tool_name": "audio_music_get", "params": {"path": "res://music/adaptive.tres"}})`.

`audio_music_create` saves a native `AudioStreamInteractive` resource from named
clips backed by existing project audio streams. Supply a new
project-local `.tres` path. The first clip is the default entry point
unless you supply `initial_clip`. `audio_music_get(path)` reports the saved
clip names, source paths, tempo and meter, initial clip and transition rules.
Saving the resource creates a file outside editor undo.

For beat-synced music, use dedicated imported copies of your music sources if
other scenes already depend on their import settings. For each Ogg Vorbis clip
in this example, call `filesystem_manage` with `op="import_get"` and the asset
`path`. Pass its `revision` back as `expected_revision` in `op="import_set"`
with the same `path`, `options={"bpm": 120.0, "bar_beats": 4, "loop": true}` and
`reimport=true`. Use the actual tempo and meter of your tracks and enable
looping for clips intended to sustain until a switch. An enabled fade and
beat/bar timing require a positive BPM on the outgoing stream. Bar timing
also requires a positive `bar_beats`. WAV imports lack this musical metadata.

This `custom_manage` call creates the resource in the existing music directory
after both sources are imported.

```json
{
  "op": "invoke",
  "params": {
    "tool_name": "audio_music_create",
    "params": {
      "path": "res://music/adaptive.tres",
      "clips": [
        {
          "name": "exploration",
          "stream_path": "res://music/exploration.ogg"
        },
        {
          "name": "combat",
          "stream_path": "res://music/combat.ogg"
        }
      ],
      "initial_clip": "exploration",
      "transitions": [
        {
          "from": "exploration",
          "to": "combat",
          "when": "next_bar",
          "fade": "cross",
          "fade_beats": 2
        }
      ]
    }
  }
}
```

Transitions are directional. Add a separate `combat` to `exploration` pair to
customize the return. `when` accepts `immediate` (the default), `next_beat`,
`next_bar` or `end`. `start_at` defaults to `start` and also accepts
`same_position` for `immediate`, `next_beat` and `next_bar`.
`end` requires a finite, positive outgoing stream length. If a non-looping
clip's BPM and Beat Count place its declared end before the file ends, adjust
the Beat Count or use a different timing.
`fade` accepts `disabled` (the default), `in`, `out` or `cross`. `fade_beats`
defaults to one beat and accepts a positive number of beats.

Use `"*"` in `from`, `to`, or both to set defaults for multiple clips. Godot
checks the exact pair first, then the named source with any destination, then
any source with the named destination, then the all-clips rule. The input
array order has no effect. For a score with `forest`, `stealth`, `cave`, and
`battle` clips, use these transition rules.

```json
[
  {"from": "*", "to": "*", "when": "end"},
  {"from": "*", "to": "battle", "when": "next_bar"},
  {"from": "stealth", "to": "*", "when": "next_beat"},
  {"from": "cave", "to": "battle", "when": "immediate"}
]
```

`forest` to `battle` waits for the next bar. `stealth` to `battle` uses
`stealth` to `"*"` and waits for the next beat because the named source takes
priority. `cave` to `battle` switches immediately. `cave` to `forest` uses the
all-clips rule and waits for the end of `cave`.

Use each rule key once. `"*"` is reserved for transition endpoints. Named
pairs must use distinct clips, and wildcard rules can also apply when
requesting the clip already playing. `audio_music_get` returns `"*"` for
wildcard endpoints and flags them with `from_any=true` and `to_any=true`
on the respective sides.

Every rule must use valid names, values, and field combinations. Checks that
depend on the matched audio, including tempo, duration, fillers, and
auto-advance compatibility, apply only to pairs where that rule wins. For
example, the exact `cave` to `battle` rule lets `cave` be a WAV without BPM
metadata. `forest` still needs tempo and meter for the next-bar rule.

To play a one-shot stinger on the way into combat, import a non-looping
`res://music/combat_stinger.wav` and append
`{"name": "combat_stinger", "stream_path": "res://music/combat_stinger.wav"}`
to `clips`. Use this exploration-to-combat rule with a quarter-beat fade.

```json
{
  "from": "exploration",
  "to": "combat",
  "when": "next_bar",
  "start_at": "start",
  "fade": "cross",
  "fade_beats": 0.25,
  "filler_clip": "combat_stinger"
}
```

The filler must name a clip distinct from `from` and `to`.
When a transition has a filler, explicitly set `fade` to `in` or `cross`.
In Godot 4.7, a filler paired with `disabled` or `out` gives the destination
a one-second fade-in, even when you request a different duration.
`audio_music_create` rejects those combinations, including an omitted `fade`,
which defaults to `disabled`. `audio_music_get` reports the native settings
of existing scores.

The filler starts at the rule's transition time. Godot delays the destination
by the filler's duration while playing the filler without its own transition
fade. Fillers must be non-looping WAV, Ogg Vorbis, or MP3 streams with a
finite, positive audio length and scheduled duration. Godot uses the imported
audio length unless both BPM and Beat Count are positive, in which case it
uses `beat_count * 60 / bpm` seconds.
A shorter scheduled duration can let the filler tail overlap the destination.
A longer duration can leave a gap before the destination begins.

For a manual switch with no matching rule, Godot starts the destination at
its beginning and fades out the outgoing clip at the next beat. Without
outgoing BPM metadata, that fallback begins immediately. Its fade lasts one
beat with BPM metadata or one second without it.

Give a one-shot cue a `next_clip` to continue automatically. In this example,
`fanfare` and `buildup` have looping disabled, and `battle` loops.

```json
[
  {"name": "fanfare", "stream_path": "res://music/fanfare.wav", "next_clip": "buildup"},
  {"name": "buildup", "stream_path": "res://music/buildup.wav", "next_clip": "battle"},
  {"name": "battle", "stream_path": "res://music/battle.wav"}
]
```

Use this array for `clips` and set `initial_clip="fanfare"` to play the whole
sequence. You can also request `buildup` during playback and let it advance
to `battle`. Godot starts the target from its beginning at the cue's effective
end, using the same duration rules as an `end` transition. The cue must be a
finite, non-looping WAV, Ogg Vorbis, or MP3 stream. `next_clip` must name a
different clip in the same score, and the target may loop. `audio_music_get`
reports `next_clip` and `auto_advance="enabled"` on the saved cue.

The automatic switch works without a transition rule. If the pair has a
rule, Godot uses its fade and overrides `when` and `start_at` for the
automatic switch. A manual switch still follows the rule's timing and
start position. For an `in` or `cross` fade into a cue with `next_clip`,
use `start_at="start"` and make the fade shorter than the cue so Godot can
schedule the follow-on. Keep fillers separate from these cues. A transition
with a filler cannot enter a cue with `next_clip`, and the cue itself cannot
be a filler. You can name the same audio again for use as a filler.

In the open scene, use core `audio_manage` for the player controls. Use an existing
`AudioStreamPlayer` or call `player_create`
to add one. Assign `res://music/adaptive.tres` using `player_set_stream`, then
call `play` with the player path. Call `audio_music_switch` with the same
`player_path` and `clip="combat"`. This requests a transition on the live
editor playback, so the audible switch follows the resource's timing rule.
The response includes `previous_clip` and `requested_clip`. Requesting the
clip already playing can restart it. Use `stop` to end the preview. Save the
scene to keep the stream assignment for your game.

In game code, run this after the node has started playing, for example via
Autoplay.

```gdscript
@onready var music: AudioStreamPlayer = $Music

func enter_combat() -> void:
	if music.has_stream_playback():
		var playback := music.get_stream_playback() as AudioStreamPlaybackInteractive
		if playback != null:
			playback.switch_to_clip_by_name(&"combat")
```

## Run the music acceptance tests

Install the test dependencies with `python -m pip install godot-ai==4.4.2 pytest pytest-asyncio psutil`.
Set `GODOT_BIN` to the Godot 4.7+ executable and `GODOT_AI_PLUGIN_ZIP` to the released
Godot AI plugin ZIP. To verify a packaged toolkit, also set `AUDIO_TOOLKIT_ZIP` to its
install ZIP. Run `python -m pytest -sv tests/music` from the repository root.
The tests create temporary projects and editor profiles, reopen saved scores,
and check the stereo mixer output from real preview players.
