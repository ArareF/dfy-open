extends Node
## 帮手进程只通过管道传消息；声音仍是二进制。
signal received(message: Dictionary, data: PackedByteArray)

var process: Dictionary
var reader := Thread.new()
var errors := Thread.new()
var closing := false
var available := false
var pending: Array[Dictionary] = []

func start() -> void:
	var dir := OS.get_executable_path().get_base_dir().path_join("ears")
	var python := dir.path_join("python/python.exe")
	if OS.has_feature("editor"):
		dir = ProjectSettings.globalize_path("res://ears")
		python = ProjectSettings.globalize_path("res://").path_join("../../.venv/Scripts/python.exe").simplify_path()
	var data_dir := OS.get_user_data_dir()
	if "--review" in OS.get_cmdline_user_args():
		data_dir = ProjectSettings.globalize_path("res://build/review_user")
	var arguments := ["-X", "utf8", dir.path_join("main.py"), str(OS.get_process_id()), data_dir]
	if "--review" in OS.get_cmdline_user_args():
		python = OS.get_environment("DESKTOP_REVIEW_PYTHON")
		arguments.append("--review")
	process = OS.execute_with_pipe(python, arguments)
	if process.is_empty():
		received.emit({"type": "error", "text": "耳朵和连接进程没能打开。"}, PackedByteArray())
		return
	reader.start(_read.bind(process.stdio))
	errors.start(_errors.bind(process.stderr))

func send(message: Dictionary) -> void:
	if not available:
		pending.append(message.duplicate(true))
		return
	process.stdio.store_line(JSON.stringify(message))
	process.stdio.flush()

func connected() -> void:
	available = true
	for message in pending:
		send(message)
	pending.clear()

func _read(pipe: FileAccess) -> void:
	while pipe.get_error() == OK:
		var length := pipe.get_32()
		if pipe.get_error() != OK:
			break
		if length > 8388608:
			push_error.call_deferred("帮手进程交回的消息太大")
			break
		var message = JSON.parse_string(pipe.get_buffer(length).get_string_from_utf8())
		var size := pipe.get_32()
		var data := pipe.get_buffer(size)
		if not message is Dictionary:
			push_error.call_deferred("帮手进程交回的消息看不懂")
			break
		received.emit.call_deferred(message, data)
	if not closing:
		received.emit.call_deferred({"type": "error", "text": "连接进程停下了，请重新打开。"}, PackedByteArray())

func _errors(pipe: FileAccess) -> void:
	while pipe.get_error() == OK:
		var line := pipe.get_line()
		if not line.is_empty():
			push_error.call_deferred(line)

func _exit_tree() -> void:
	closing = true
	if not process.is_empty():
		send({"type": "quit"})
		reader.wait_to_finish()
		errors.wait_to_finish()
