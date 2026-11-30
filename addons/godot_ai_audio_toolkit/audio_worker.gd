@tool
extends RefCounted

const ErrorCodes := preload("res://addons/godot_ai/utils/error_codes.gd")
const SCRIPT := "res://addons/godot_ai_audio_toolkit/audio_worker.py"
const SETTING := "godot_ai_audio_toolkit/python_path"
const MAX_REQUEST := 3 * 1024 * 1024
const MAX_RESPONSE := 64 * 1024
const MAX_JOBS := 4
const PROBE := "import json,sys; print(json.dumps({'data': {'executable':sys.executable, 'supported':(3,11)<=sys.version_info[:2]<=(3,14)}}))"
static var _jobs := 0
static var _python := ""
static var _selection := ""
static var _enabled := true
static var _generation := 0
static var _children: Dictionary[int, bool] = {}


static func set_enabled(enabled: bool) -> void:
	if _enabled == enabled:
		return
	_enabled = enabled
	_generation += 1
	if not enabled:
		for pid in _children:
			if OS.is_process_running(pid):
				OS.kill(pid)


static func quiesce_for_script_swap() -> Dictionary:
	return {"ok": _jobs == 0, "active_requests": _jobs}


static func request(op: String, params: Dictionary, ctx: McpCallContext) -> Dictionary:
	var generation := _generation
	if not _enabled or ctx.spec == null or McpToolRegistry.get_instance().get_spec(ctx.spec.name) != ctx.spec:
		return _failure("Audio Toolkit was disabled or reloaded")
	if _jobs >= MAX_JOBS:
		return _failure("Audio workers are busy; retry when another request finishes")
	if ctx.is_expired():
		return _failure("Audio request expired before the worker started")
	var input := (JSON.stringify({
		"op": op, "params": params, "project_root": ProjectSettings.globalize_path("res://"),
	}) + "\n").to_utf8_buffer()
	if input.size() > MAX_REQUEST:
		return _failure("Audio worker request exceeds 3 MiB")
	_jobs += 1
	var resolved := await _resolve_python(ctx, generation)
	if resolved.has("error"):
		_jobs -= 1
		return resolved
	var args := PackedStringArray(["-I", "-B", ProjectSettings.globalize_path(SCRIPT)])
	var response := await _execute(resolved.data.executable, args, input, ctx, generation)
	_jobs -= 1
	return response


static func _resolve_python(ctx: McpCallContext, generation: int) -> Dictionary:
	var settings := EditorInterface.get_editor_settings()
	var selected := String(settings.get_setting(SETTING)) if settings.has_setting(SETTING) else ""
	if not selected.is_empty() and not selected.is_absolute_path():
		return _failure("Set %s to an absolute Python executable path" % SETTING)
	if selected == _selection and not _python.is_empty() and FileAccess.file_exists(_python):
		return {"data": {"executable": _python}}
	var candidates: Array[String] = []
	if not selected.is_empty():
		candidates.append(selected)
	else:
		var windows := OS.get_name() == "Windows"
		var names := ["python.exe", "python3.exe", "py.exe"] if windows else ["python3", "python"]
		var dirs := OS.get_environment("PATH").split(";" if windows else ":", false)
		for name in names:
			for entry in dirs:
				var directory := entry.strip_edges().trim_prefix('"').trim_suffix('"')
				if not directory.is_absolute_path() or directory.to_lower().replace("\\", "/").ends_with("/windowsapps"):
					continue
				var path := directory.path_join(name)
				if FileAccess.file_exists(path) and not candidates.has(path):
					candidates.append(path)
	for executable in candidates:
		if ctx.is_expired() or generation != _generation:
			break
		var args := PackedStringArray()
		if executable.get_file().to_lower() == "py.exe":
			args.append("-3")
		args.append_array(PackedStringArray(["-I", "-B", "-c", PROBE]))
		var response := await _execute(executable, args, PackedByteArray(), ctx, generation)
		var data: Dictionary = response.get("data", {})
		var resolved := String(data.get("executable", ""))
		if data.get("supported") == true and resolved.is_absolute_path() and FileAccess.file_exists(resolved):
			_selection = selected
			_python = resolved
			return {"data": {"executable": resolved}}
	return _failure("Python 3.11–3.14 is required. Set the editor setting %s to its absolute executable path." % SETTING)


## A blocking write can exceed an OS pipe's buffer, so it runs on a worker
## thread. Response pipes are drained each frame to keep both sides moving.
static func _execute(executable: String, args: PackedStringArray, input: PackedByteArray, ctx: McpCallContext, generation: int) -> Dictionary:
	if not _enabled or generation != _generation or ctx.is_expired():
		return _failure("Audio request was cancelled before launch")
	var child := OS.execute_with_pipe(executable, args, true)
	if child.is_empty():
		return _failure("Could not start Python at %s" % executable)
	var pid := int(child.pid)
	_children[pid] = true
	var pipe: FileAccess = child.stdio
	var err_pipe: FileAccess = child.stderr
	var writer := Thread.new()
	if not input.is_empty() and writer.start(pipe.store_buffer.bind(input)) != OK:
		if OS.is_process_running(pid):
			OS.kill(pid)
		_children.erase(pid)
		return _failure("Could not send the audio worker request")
	var output := PackedByteArray()
	var errors := PackedByteArray()
	var failure := ""
	var tree := Engine.get_main_loop() as SceneTree
	while OS.is_process_running(pid):
		_drain(pipe, output)
		_drain(err_pipe, errors)
		if ctx.is_expired() or output.size() > MAX_RESPONSE or errors.size() > MAX_RESPONSE:
			failure = "Audio worker deadline or response size limit exceeded"
			OS.kill(pid)
			break
		await tree.process_frame
	_children.erase(pid)
	if generation != _generation:
		failure = "Audio Toolkit was disabled or reloaded during the request"
	while writer.is_alive():
		await tree.process_frame
	if writer.is_started() and writer.wait_to_finish() != true:
		failure = "Could not send the entire request to the audio worker"
	if not failure.is_empty():
		return _failure(failure)
	# The direct child has exited, so these final bounded reads reach EOF.
	output.append_array(pipe.get_buffer(MAX_RESPONSE + 1 - output.size()))
	errors.append_array(err_pipe.get_buffer(MAX_RESPONSE + 1 - errors.size()))
	if output.size() > MAX_RESPONSE or errors.size() > MAX_RESPONSE:
		return _failure("Audio worker response exceeds 64 KiB")
	var json := JSON.new()
	if json.parse(output.get_string_from_utf8()) != OK or not json.data is Dictionary:
		return _failure("Audio worker did not return a JSON result. %s" % errors.get_string_from_utf8().left(320))
	var result: Dictionary = json.data
	if not result.get("data") is Dictionary and not result.get("error") is Dictionary:
		return _failure("Audio worker returned an invalid result")
	return result


static func _drain(pipe: FileAccess, target: PackedByteArray) -> void:
	var available := mini(pipe.get_length(), MAX_RESPONSE + 1 - target.size())
	if available > 0:
		target.append_array(pipe.get_buffer(available))


static func _failure(message: String) -> Dictionary:
	return ErrorCodes.make(ErrorCodes.INTERNAL_ERROR, message)
