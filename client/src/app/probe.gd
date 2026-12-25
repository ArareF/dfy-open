class_name Probe
extends Node
## 桌面的性能探针：每分钟往日志（user://logs/godot.log）里写一行 [probe]，看客户端在别的电脑上吃多少——
## 一秒画几帧、最慢的一帧多久、每帧画面在 CPU / 显卡上各花多久、画了几次、显存、节点数、窗口多大、这会儿开着什么，
## 外加这一分钟里收了哪些消息、排了几次版、截了几次屏、耳朵交回几块（别处调 Probe.count，写完清零）。
## 启动时先写一行这台的显卡、屏幕、帧数上限。只读、只写本机日志，不发给身体。

const EVERY_SECONDS := 60.0

static var _counts := {}

var describe := Callable()  # 主场景给：这会儿开着什么，返回一小段字

var _vp := RID()
var _since_us := 0
var _last_us := 0
var _worst_us := 0
var _frames_at := 0
var _cpu_ms := 0.0
var _gpu_ms := 0.0
var _gpu_worst := 0.0
var _samples := 0


static func count(what: String) -> void:
	_counts[what] = int(_counts.get(what, 0)) + 1


func _ready() -> void:
	_vp = get_viewport().get_viewport_rid()
	RenderingServer.viewport_set_measure_render_time(_vp, true)
	var screen := DisplayServer.window_get_current_screen()
	print("[probe] 显卡 %s（%s %s）| 屏 %s @%.0fHz dpi %d | 帧数上限 %d 垂直同步 %d 省电 %s" % [
		RenderingServer.get_video_adapter_name(), RenderingServer.get_video_adapter_vendor(),
		RenderingServer.get_video_adapter_api_version(), DisplayServer.screen_get_size(screen),
		DisplayServer.screen_get_refresh_rate(screen), DisplayServer.screen_get_dpi(screen),
		Engine.max_fps, DisplayServer.window_get_vsync_mode(), OS.low_processor_usage_mode])
	_restart()


func _restart() -> void:
	_since_us = Time.get_ticks_usec()
	_last_us = _since_us
	_worst_us = 0
	_frames_at = Engine.get_frames_drawn()
	_cpu_ms = 0.0
	_gpu_ms = 0.0
	_gpu_worst = 0.0
	_samples = 0
	_counts.clear()


func _process(_delta: float) -> void:
	var now := Time.get_ticks_usec()
	_worst_us = maxi(_worst_us, now - _last_us)
	_last_us = now
	var gpu := RenderingServer.viewport_get_measured_render_time_gpu(_vp)
	_cpu_ms += RenderingServer.viewport_get_measured_render_time_cpu(_vp)
	_gpu_ms += gpu
	_gpu_worst = maxf(_gpu_worst, gpu)
	_samples += 1
	if now - _since_us >= EVERY_SECONDS * 1e6:
		_report(now)
		_restart()


func _report(now: int) -> void:
	var secs := (now - _since_us) / 1e6
	var n := maxi(_samples, 1)
	var keys := _counts.keys()
	keys.sort()
	var counted := PackedStringArray()
	for k in keys:
		counted.append("%s×%d" % [k, _counts[k]])
	print("[probe] 帧 %.1f/s 最慢 %dms | 画 cpu %.2fms gpu %.2fms（最慢 %.1f）| 绘制 %d 次 | 显存 %dMB | 节点 %d 孤儿 %d | 窗口 %s | %s | %s" % [
		(Engine.get_frames_drawn() - _frames_at) / secs, _worst_us / 1000,
		_cpu_ms / n, _gpu_ms / n, _gpu_worst,
		Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME),
		Performance.get_monitor(Performance.RENDER_VIDEO_MEM_USED) / 1048576.0,
		Performance.get_monitor(Performance.OBJECT_NODE_COUNT), Performance.get_monitor(Performance.OBJECT_ORPHAN_NODE_COUNT),
		get_window().size, describe.call() if describe.is_valid() else "", " ".join(counted) if not counted.is_empty() else "没收到什么"])
