@tool
extends RefCounted

const Score := preload("music_score.gd")
const Worker := preload("audio_worker.gd")
const ErrorCodes := preload("res://addons/godot_ai/utils/error_codes.gd")
const TOOL_PATH := "res://addons/godot_ai_audio_toolkit/music.gd"


static func tools(source_path: String) -> Array[McpCustomToolSpec]:
	var string := {"type": "string"}
	var clip := {"type": "object", "required": ["name", "stream_path"], "additionalProperties": false,
		"properties": {"name": string, "stream_path": string, "next_clip": string}}
	var transition := {"type": "object", "required": ["from", "to"], "additionalProperties": false,
		"properties": {"from": string, "to": string, "when": {"enum": Score.WHEN.keys()},
			"start_at": {"enum": Score.START_AT.keys()}, "fade": {"enum": Score.FADE.keys()},
			"fade_beats": {"type": "number"}, "filler_clip": string}}
	var specs: Array[McpCustomToolSpec] = []
	for item in [
		["audio_music_create", &"create", "Save a native adaptive score from ordered named clips, one-shot cues, wildcard transitions, beat/bar timing, fills and fades.", ["path", "clips"],
			{"path": string, "clips": {"type": "array", "items": clip, "minItems": 1, "maxItems": 63},
			"initial_clip": string, "transitions": {"type": "array", "items": transition}}],
		["audio_music_get", &"inspect", "Read the saved native clip order, sources, tempo, cue links and transitions.", ["path"], {"path": string}],
		["audio_music_switch", &"switch_clip", "Request a named clip on a playing editor preview and keep the same AudioStreamPlaybackInteractive.", ["player_path", "clip"], {"player_path": string, "clip": string}],
	]:
		var spec := McpCustomToolSpec.new()
		spec.name = item[0]
		spec.method = item[1]
		spec.description = item[2]
		spec.params_schema = {"type": "object", "additionalProperties": false, "required": item[3], "properties": item[4]}
		spec.script_path = TOOL_PATH
		spec.source_path = source_path
		if spec.method == &"create":
			spec.requires_writable = true
			spec.deferred = true
			spec.timeout_ms = 30000
		specs.append(spec)
	return specs


func inspect(params: Dictionary, _ctx: McpCallContext) -> Dictionary:
	return Score.inspect(params)


func switch_clip(params: Dictionary, _ctx: McpCallContext) -> Dictionary:
	var player_path: Variant = params.get("player_path", "")
	var requested: Variant = params.get("clip", "")
	if not player_path is String or not requested is String:
		return ErrorCodes.make(ErrorCodes.WRONG_TYPE, "player_path and clip must be strings")
	if player_path.is_empty() or requested.is_empty():
		return ErrorCodes.make(ErrorCodes.MISSING_REQUIRED_PARAM, "player_path and clip are required")
	var resolved := _resolve_player(player_path)
	if resolved.has("error"):
		return resolved
	var player: Node = resolved.player
	var stream := player.stream as AudioStreamInteractive
	if stream == null:
		return ErrorCodes.make(ErrorCodes.WRONG_TYPE, "Assign an AudioStreamInteractive to %s before switching clips" % player_path)

	var target := -1
	for i in stream.clip_count:
		if stream.get_clip_name(i) == StringName(requested):
			if target >= 0:
				return ErrorCodes.make(ErrorCodes.VALUE_OUT_OF_RANGE, "Clip name '%s' is ambiguous; give the clips distinct names" % requested)
			target = i
	if target < 0 or stream.get_clip_stream(target) == null:
		return ErrorCodes.make(ErrorCodes.VALUE_OUT_OF_RANGE, "No playable clip named '%s' on %s" % [requested, player_path])
	if not player.playing or player.stream_paused or not player.has_stream_playback():
		return ErrorCodes.make(ErrorCodes.VALUE_OUT_OF_RANGE, "Start or resume editor preview on %s before switching clips" % player_path)
	var playback := player.get_stream_playback() as AudioStreamPlaybackInteractive
	if playback == null:
		return ErrorCodes.make(ErrorCodes.WRONG_TYPE, "The active preview on %s does not have interactive playback; restart preview with its AudioStreamInteractive" % player_path)

	var previous: Variant = Score.clip_name(stream, playback.get_current_clip_index())
	playback.switch_to_clip(target)
	return {"data": {
		"player_path": player_path,
		"previous_clip": previous if previous != "" else null,
		"requested_clip": requested,
		"undoable": false,
		"reason": "Runtime preview switch; Godot schedules the transition",
	}}


func _resolve_player(player_path: String, for_write: bool = false) -> Dictionary:
	var resolved := McpNodeValidator.resolve_or_error(player_path, "player_path", "", for_write)
	if resolved.has("error"):
		return resolved
	var node: Node = resolved.node
	var is_player := node is AudioStreamPlayer \
		or node is AudioStreamPlayer2D \
		or node is AudioStreamPlayer3D
	if not is_player:
		return ErrorCodes.make(
			ErrorCodes.WRONG_TYPE,
			"Node at %s is not an AudioStreamPlayer/2D/3D (got %s)" % [player_path, node.get_class()]
		)
	return {"player": node}

func create(params: Dictionary, ctx: McpCallContext) -> Dictionary:
	_create_deferred.call_deferred(params, ctx)
	return {"_deferred": true}


static func _create_deferred(params: Dictionary, ctx: McpCallContext) -> void:
	if ctx.is_expired():
		ctx.send_deferred(ErrorCodes.make(ErrorCodes.INTERNAL_ERROR, "Music request expired"))
		return
	var prepared := Score.prepare(params)
	if prepared.has("error"):
		ctx.send_deferred(prepared)
		return
	var path: String = params.path
	var result := await Worker.request("publish_score", {"path": path, "content_base64": prepared.content_base64}, ctx)
	if result.has("data"):
		EditorInterface.get_resource_filesystem().update_file(path)
		var data: Dictionary = prepared.description
		data.merge({"resource_path": path, "overwritten": false, "undoable": false,
			"reason": "The score is a persistent project file", "cleanup": {"rm": [path]}})
		result = {"data": data}
	ctx.send_deferred(result)


func quiesce_for_script_swap() -> Dictionary:
	return Worker.quiesce_for_script_swap()
