class_name PresenceSense
extends Node
## "我在"的自动判：开着软件就算在；键鼠没动、前台不全屏、电脑没出声，三条都不成立持续 5 分钟才熄，
## 任一条又成立马上亮（"马上"指下一次采样，最多 2 秒）。手动熄了不再自动亮，直到手动再打开。
## 系统信号由 presence_helper.ps1 报（桌宠自己出的声不算，她说话不撑着"我在"）。助手起不来或挂了就一直算在，
## 不能因为判不到把他关在外面。

signal changed(on: bool)
## 每次采样后：哪些程序正在出声（进程名，小写、不带 .exe；耳朵据此不听名单里的）
signal sounding(names: PackedStringArray)

const HELPER_RES := "res://src/senses/presence_helper.ps1"
const SAMPLE_INTERVAL_MS := 2000
const IDLE_WINDOW_MS := 5 * 60 * 1000
const AUDIO_PEAK_MIN := 0.001
## 连续几次采样都有声才算在出声：一声消息提示音不到这么久，不该让它以为他还在（10 分钟一声的群也够一直亮着了）
const AUDIO_SUSTAIN_SAMPLES := 3

var manual_off := false

var _auto := true
var _on := true
var _audio_streak := 0
var _busy_at_ms := -1  # 最近一次全屏或持续出声的时刻；-1 是还没有过
var _pid := -1
var _thread: Thread
var _stopping := false


func is_on() -> bool:
	return _on


func start() -> void:
	var proc := PowershellHelper.spawn(HELPER_RES, [str(SAMPLE_INTERVAL_MS), str(OS.get_process_id())])
	if proc.is_empty():
		push_error("[presence] 助手起不来，自动判不了，一直算在（手动开关照常）")
		return
	_pid = proc.pid
	_thread = Thread.new()
	_thread.start(_read_loop.bind(proc.stdio))


func _exit_tree() -> void:
	_stopping = true
	if _pid != -1:
		OS.kill(_pid)
		_pid = -1
	if _thread != null:
		_thread.wait_to_finish()
		_thread = null


## 手动开关：关了不再自动亮；再打开回到自动判，这一下本身就算他在
func set_manual(on: bool) -> void:
	manual_off = not on
	if on:
		touch()
	else:
		_apply()


## 他刚当面做了点什么（打字发话）：等不及下一次采样，先亮，保证 presence 排在 say 前面发出去
func touch() -> void:
	_busy_at_ms = Time.get_ticks_msec()
	_auto = true
	_apply()


## 一次采样。now_ms 由外面传，测试不用真等 5 分钟
func sample(now_ms: int, idle_ms: int, fullscreen: bool, peak: float) -> void:
	_audio_streak = _audio_streak + 1 if peak >= AUDIO_PEAK_MIN else 0
	if fullscreen or _audio_streak >= AUDIO_SUSTAIN_SAMPLES:
		_busy_at_ms = now_ms
	_auto = idle_ms < IDLE_WINDOW_MS or (_busy_at_ms != -1 and now_ms - _busy_at_ms < IDLE_WINDOW_MS)
	_apply()


func _apply() -> void:
	var on := _auto and not manual_off
	if on != _on:
		_on = on
		print("[presence] %s" % ("亮" if on else ("手动熄" if manual_off else "自动熄")))
		changed.emit(on)


func _read_loop(stdio: FileAccess) -> void:
	while stdio.is_open() and stdio.get_error() == OK:
		var line := stdio.get_line().strip_edges()
		if line.begins_with("sample "):
			var parts := line.split(" ")
			if parts.size() >= 4:
				_on_sample.call_deferred(int(parts[1]), parts[2] == "1", float(parts[3]))
			if parts.size() >= 5:
				_on_sounding.call_deferred(parts[4])
		elif line.begins_with("error"):
			push_warning.call_deferred("[presence] 助手报错，这一路信号判不到：%s" % line)
	_on_helper_gone.call_deferred()


func _on_sounding(field: String) -> void:
	var names := PackedStringArray()
	for item in field.split("|", false):
		var pair := item.split("=")
		if pair.size() == 2 and float(pair[1]) >= AUDIO_PEAK_MIN:
			names.append(pair[0].to_lower())
	sounding.emit(names)


func _on_sample(idle_ms: int, fullscreen: bool, peak: float) -> void:
	sample(Time.get_ticks_msec(), idle_ms, fullscreen, peak)


func _on_helper_gone() -> void:
	if _stopping:
		return
	push_error("[presence] 助手退出了，自动判不了，一直算在（手动开关照常）")
	_auto = true
	_apply()
