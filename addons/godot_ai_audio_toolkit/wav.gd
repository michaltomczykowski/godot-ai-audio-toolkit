@tool
extends RefCounted

const Worker := preload("res://addons/godot_ai_audio_toolkit/audio_worker.gd")
const SCRIPT_PATH := "res://addons/godot_ai_audio_toolkit/wav.gd"


static func _spec(name: String, source_path: String, writable: bool) -> McpCustomToolSpec:
	var spec := McpCustomToolSpec.new()
	spec.name = name
	spec.script_path = SCRIPT_PATH
	spec.method = StringName(name)
	spec.source_path = source_path
	spec.source = "Godot AI Audio Toolkit"
	spec.deferred = true
	spec.timeout_ms = 30000
	spec.requires_writable = writable
	spec.undoable = false
	return spec


static func clip_spec(source_path: String) -> McpCustomToolSpec:
	var spec := _spec("wav_clip", source_path, true)
	spec.description = "Write a new PCM16 WAV from a frame-aligned source interval, optionally fading each end."
	spec.params_schema = {"type": "object", "additionalProperties": false,
		"required": ["source_path", "path", "start_seconds", "end_seconds"],
		"properties": {"source_path": {"type": "string"}, "path": {"type": "string"},
			"start_seconds": {"type": "number", "minimum": 0}, "end_seconds": {"type": "number", "minimum": 0},
			"fade_in_seconds": {"type": "number", "minimum": 0}, "fade_out_seconds": {"type": "number", "minimum": 0}}}
	return spec


static func loop_spec(source_path: String) -> McpCustomToolSpec:
	var spec := _spec("wav_loop_find", source_path, false)
	spec.description = "Rank loop boundaries in a mono or stereo PCM16 WAV and return half-open source frame ranges."
	spec.params_schema = {"type": "object", "additionalProperties": false, "required": ["source_path"],
		"properties": {"source_path": {"type": "string"},
			"start_seconds": {"type": "number", "minimum": 0}, "end_seconds": {"type": "number", "minimum": 0},
			"min_loop_seconds": {"type": "number", "exclusiveMinimum": 0},
			"max_candidates": {"type": "integer", "minimum": 1, "maximum": 10}}}
	return spec


func wav_clip(params: Dictionary, ctx: McpCallContext) -> Dictionary:
	_complete.call_deferred("wav_clip", params, ctx)
	return {"_deferred": true}


func wav_loop_find(params: Dictionary, ctx: McpCallContext) -> Dictionary:
	_complete.call_deferred("wav_loop_find", params, ctx)
	return {"_deferred": true}


static func _complete(op: String, params: Dictionary, ctx: McpCallContext) -> void:
	var result: Dictionary = await Worker.request(op, params, ctx)
	if result.has("data"):
		# Godot's JSON parser reads worker numbers as floats. Restore PCM indices
		# and counts before they reach clients that use them for sample indexing.
		var data: Dictionary = result.data
		_restore_integer_fields(data, ["sample_rate", "channels", "start_frame", "end_frame", "frame_count"])
		if op == "wav_clip":
			_restore_integer_fields(data, ["fade_in_frames", "fade_out_frames"])
			EditorInterface.get_resource_filesystem().update_file(data.path)
		else:
			_restore_integer_fields(data, ["min_loop_frames"])
			for candidate: Dictionary in data.candidates:
				_restore_integer_fields(candidate, ["start_frame", "end_frame", "frame_count"])
	if not ctx.is_expired():
		ctx.send_deferred(result)


static func _restore_integer_fields(data: Dictionary, keys: Array) -> void:
	for key in keys:
		data[key] = int(data[key])


func quiesce_for_script_swap() -> Dictionary:
	return Worker.quiesce_for_script_swap()
