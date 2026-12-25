class_name DevReload
extends Node
## 开发期自动应用改动（11-08 用户要）：只在从工程目录跑时起作用，装好的版本不开（导出的模板没有 editor 特性）。
## 每秒看一次：
## - 工程里的代码、场景、素材、脚本变了，等它停下来不再变：增删了文件或改了要导入的素材（带 .import 的）先导入，
##   再查改过的 .gd 的语法（有错只打日志、照旧跑旧的），然后起一个新的自己、旧的退出。
## - user://settings.cfg 被外面改了（不是自己 save 的），同样重启，新设置全部生效。
## 重启时不发 presence off：身体在宽限内看到同一台连回来，当作没断过。

signal restart_requested

const POLL_SECONDS := 1.0
const SETTLE_MS := 1500                       # 最后一次变动后等这么久再重启，一次改好几个文件只重启一回
const SKIP_DIRS := [".godot", "__pycache__"]  # 另外以 . 开头的目录都不看（ears/.venv、ears/.models）
const WATCH_EXT := ["gd", "tscn", "tres", "gdshader", "json", "cfg", "ps1", "py", "p2lrt", "png", "toml"]
const TOOL_LOG := "user://dev/tool.log"       # 导入、查语法的进程写这里：不然它们会轮换 godot.log，挤掉正在跑的这份

var _root := ""
var _files := {}          # 相对路径 → 修改时间
var _changed := {}        # 这一轮攒下的变动：相对路径 → true
var _structure := false   # 增删了文件
var _settings_md5 := ""
var _last_change_ms := -1
var _settings: Settings
var _timer := Timer.new()


static func enabled() -> bool:
	return OS.has_feature("editor")


func start(settings: Settings) -> void:
	_settings = settings
	_root = ProjectSettings.globalize_path("res://")
	_files = _scan()
	_settings_md5 = FileAccess.get_md5(Settings.PATH)
	add_child(_timer)
	_timer.timeout.connect(_poll)
	_timer.start(POLL_SECONDS)
	print("[dev] 开发模式：改了代码、素材或设置会自动重启（盯着 %d 个文件）" % _files.size())


func _poll() -> void:
	var now := _scan()
	for path in now:
		if not _files.has(path):
			_structure = true
			_changed[path] = true
		elif _files[path] != now[path]:
			_changed[path] = true
	for path in _files:
		if not now.has(path):
			_structure = true
			_changed[path] = true
	var moved := now != _files  # 这一秒有没有新变动
	var md5 := FileAccess.get_md5(Settings.PATH)
	if md5 != _settings_md5:
		_settings_md5 = md5
		if md5 != _settings.saved_md5:
			_changed[Settings.PATH] = true
			moved = true
	if moved:
		_last_change_ms = Time.get_ticks_msec()
	_files = now
	if _changed.is_empty() or Time.get_ticks_msec() - _last_change_ms < SETTLE_MS:
		return
	var changed := _changed.keys()
	var structure := _structure
	_changed.clear()
	_structure = false
	_apply(changed, structure)


func _apply(changed: Array, structure: bool) -> void:
	print("[dev] 有改动：%s" % ", ".join(changed))
	var godot := OS.get_executable_path()
	var reimport := structure
	for path in changed:
		if FileAccess.file_exists("res://%s.import" % path):
			reimport = true
	if reimport:  # 先导入：新脚本的类名导入后才认得，不然下面查语法会误报
		print("[dev] 导入（新文件、素材）……")
		OS.execute(godot, _tool_args(["--import"]), [], true)
	for path in changed:
		if str(path).ends_with(".gd") and FileAccess.file_exists("res://" + path):
			var out := []
			if OS.execute(godot, _tool_args(["--check-only", "--script", "res://" + path]), out, true) != 0:
				print("[dev] %s 有错，先不重启，照旧跑旧的：\n%s" % [path, "".join(out).strip_edges()])
				return
	restart_requested.emit()


## 主场景收尾完（断开通道、停掉子进程）后调：起一个新的自己
func relaunch() -> void:
	var pid := OS.create_process(OS.get_executable_path(), OS.get_cmdline_args())
	print("[dev] 重启：新进程 %d" % pid)


func _tool_args(args: Array) -> PackedStringArray:
	DirAccess.make_dir_recursive_absolute(TOOL_LOG.get_base_dir())
	return PackedStringArray(["--headless", "--path", _root, "--log-file", ProjectSettings.globalize_path(TOOL_LOG)] + args)


func _scan() -> Dictionary:
	var out := {}
	_walk("", out)
	return out


func _walk(rel: String, out: Dictionary) -> void:
	var dir := DirAccess.open(_root.path_join(rel))
	if dir == null:
		return
	for name in dir.get_directories():
		if not name.begins_with(".") and not SKIP_DIRS.has(name):
			_walk(rel.path_join(name), out)
	for name in dir.get_files():
		if WATCH_EXT.has(name.get_extension()):
			var path := rel.path_join(name)
			out[path] = FileAccess.get_modified_time(_root.path_join(path))
