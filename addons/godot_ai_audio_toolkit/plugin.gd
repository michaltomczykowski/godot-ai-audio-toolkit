@tool
extends EditorPlugin

const Worker := preload("res://addons/godot_ai_audio_toolkit/audio_worker.gd")
const Wav := preload("res://addons/godot_ai_audio_toolkit/wav.gd")
const Music := preload("res://addons/godot_ai_audio_toolkit/music.gd")
const SOURCE_PATH := "res://addons/godot_ai_audio_toolkit/plugin.cfg"
const POLL_SECONDS := 0.5

var _registry: McpToolRegistry = null
var _poll_elapsed := 0.0


func _enter_tree() -> void:
	Worker.set_enabled(true)
	set_process(true)
	_refresh_registry()


func _exit_tree() -> void:
	Worker.set_enabled(false)
	if is_instance_valid(_registry):
		if _registry.registry_ready.is_connected(_on_registry_ready):
			_registry.registry_ready.disconnect(_on_registry_ready)
		_registry.unregister_source(SOURCE_PATH)
	_registry = null


func _process(delta: float) -> void:
	_poll_elapsed += delta
	if _poll_elapsed < POLL_SECONDS:
		return
	_poll_elapsed = 0.0
	_refresh_registry()


func _refresh_registry() -> void:
	var current := McpToolRegistry.get_instance()
	if current == _registry:
		return
	if is_instance_valid(_registry) and _registry.registry_ready.is_connected(_on_registry_ready):
		_registry.registry_ready.disconnect(_on_registry_ready)
	_registry = current
	if _registry == null:
		return
	if not _registry.registry_ready.is_connected(_on_registry_ready):
		_registry.registry_ready.connect(_on_registry_ready)
	if _registry.is_ready():
		_register_tools()


func _on_registry_ready() -> void:
	_register_tools()


func _register_tools() -> void:
	if _registry == null:
		return
	var specs: Array[McpCustomToolSpec] = [Wav.clip_spec(SOURCE_PATH), Wav.loop_spec(SOURCE_PATH)]
	specs.append_array(Music.tools(SOURCE_PATH))
	if not _registry.batch_register(specs):
		push_error("Could not register Godot AI Audio Toolkit")
