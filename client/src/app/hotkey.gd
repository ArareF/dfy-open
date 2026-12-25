class_name Hotkey
extends Node
## 全局快捷键：她的窗口平时没有键盘焦点，Godot 收不到按键，
## 所以起一个 PowerShell 子进程（hotkey_helper.ps1）监听系统按键，读它的 stdout。
## 写法：组合键如 "Ctrl+Alt+Q"；连按两次某个修饰键写成 "Ctrl+Ctrl"（也支持 Shift、Alt）。

signal pressed

const HELPER_RES := "res://src/app/hotkey_helper.ps1"
const MODE_COMBO := "combo"
const MODE_DOUBLE := "double"
const MODIFIERS := {"alt": 1, "ctrl": 2, "control": 2, "shift": 4, "win": 8}
const DOUBLE_TAP_KEYS := {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12}
const NAMED_KEYS := {"space": 0x20, "enter": 0x0D, "tab": 0x09}
const VK_F1 := 0x70
const F_KEY_COUNT := 12

var _pid := -1
var _thread: Thread


## spec 为空串表示不注册
func start(spec: String) -> void:
	stop()
	if spec == "":
		return
	var parsed := _parse(spec)
	if parsed.is_empty():
		push_error("[hotkey] 看不懂快捷键「%s」，未注册" % spec)
		return
	var hwnd := DisplayServer.window_get_native_handle(DisplayServer.WINDOW_HANDLE)
	var proc := PowershellHelper.spawn(HELPER_RES, [str(hwnd), parsed.mode, str(parsed.mods), str(parsed.vk)])
	if proc.is_empty():
		return
	_pid = proc.pid
	_thread = Thread.new()
	_thread.start(_read_loop.bind(proc.stdio, spec))


func stop() -> void:
	if _pid != -1:
		OS.kill(_pid)
		_pid = -1
	if _thread != null:
		_thread.wait_to_finish()
		_thread = null


func _exit_tree() -> void:
	stop()


func _read_loop(stdio: FileAccess, spec: String) -> void:
	while stdio.is_open() and stdio.get_error() == OK:
		var line := stdio.get_line().strip_edges()
		if line.begins_with("hotkey"):
			print("[hotkey] 触发 %s%s" % [spec, "（系统没让切到前台）" if line.ends_with("nofocus") else ""])
			pressed.emit.call_deferred()
		elif line == "ready":
			print("[hotkey] 已注册 %s" % spec)
		elif line.begins_with("error"):
			push_error.call_deferred("[hotkey] 注册 %s 失败（可能被别的程序占用）：%s" % [spec, line])


func _parse(spec: String) -> Dictionary:
	var parts := Array(spec.split("+")).map(func(p): return p.strip_edges().to_lower())
	if parts.size() == 2 and parts[0] == parts[1] and DOUBLE_TAP_KEYS.has(parts[0]):
		return {"mode": MODE_DOUBLE, "mods": 0, "vk": DOUBLE_TAP_KEYS[parts[0]]}
	var mods := 0
	var vk := -1
	for part in parts:
		if MODIFIERS.has(part):
			mods |= MODIFIERS[part]
		elif NAMED_KEYS.has(part):
			vk = NAMED_KEYS[part]
		elif part.length() == 1 and (part[0] >= "a" and part[0] <= "z" or part[0] >= "0" and part[0] <= "9"):
			vk = part.to_upper().unicode_at(0)
		elif part.begins_with("f") and part.substr(1).is_valid_int() and int(part.substr(1)) in range(1, F_KEY_COUNT + 1):
			vk = VK_F1 + int(part.substr(1)) - 1
		else:
			return {}
	if vk == -1:
		return {}
	return {"mode": MODE_COMBO, "mods": mods, "vk": vk}
