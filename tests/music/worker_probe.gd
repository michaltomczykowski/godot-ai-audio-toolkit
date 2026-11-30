@tool
extends EditorPlugin

func _enter_tree() -> void:
	var settings := EditorInterface.get_editor_settings()
	settings.set_setting("godot_ai/v4_endpoint_ports", {
		"http_port": ProjectSettings.get_setting("worker_probe/http"),
		"ws_port": ProjectSettings.get_setting("worker_probe/ws"),
	})
	_start.call_deferred()


func _start() -> void:
	for addon in ["godot_ai", "godot_ai_audio_toolkit"]:
		if not EditorInterface.is_plugin_enabled(addon):
			EditorInterface.set_plugin_enabled(addon, true)


func _process(_delta: float) -> void:
	for command: String in ["disable", "enable"]:
		var path := "res://." + command + "-request"
		if FileAccess.file_exists(path):
			DirAccess.remove_absolute(ProjectSettings.globalize_path(path))
			EditorInterface.set_plugin_enabled("godot_ai_audio_toolkit", command == "enable")
			var ack := FileAccess.open("res://." + command + "-ack", FileAccess.WRITE)
			ack.store_string(JSON.stringify({"pid": OS.get_process_id()}))
