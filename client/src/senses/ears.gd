class_name Ears
extends Node
## 耳朵：桌面上录他这边的声音。起 client/ears 的 Python 子进程（带上这边的进程号），录两路、各开各关，
## 都降成 Protocol.SOUND_RATE 的单声道，一小块一小块交回来：
## - 电脑里放出来的：系统放出来的全部声音，排除这个客户端和它起的程序（她的声音录不进来，她说话时照样听），
##   全静的小块只报多长。这里按音量切段，和麦克风同一个切法（MicSense.Cutter、MIC_* 常量），切好的一段经 cut 交出去。
##   set_listening 开关。
## - 麦克风：子进程拿音箱放的声音当参照消掉回声再交（音箱外放时漏进麦克风的视频声、她的声音），经 mic 交给
##   桌面的麦克风来源（MicEars），切段、判活没活着在 MicSense。set_mic 开关。
## 写成字、判是不是对她说的在身体那边（Picker 经身体问），本机不听写。不听的那一路子进程把设备里来的倒掉，这里攒到一半的也丢掉。
## 名单里的程序在出声（"我在"的助手每 2 秒报一次，app 调 taint）：和那一刻挨着的那一段整段不要。
## 子进程起不来、退出了就当没声音（写日志），通话照常：电脑的声音没有，麦克风一阵收不到就报成没开（MicSense.alive）。
## 音频只在内存里。
## 每起一个子进程记一代（_gen，停的时候也加一）：她改看、听时通话在同一帧里关了又开，旧进程迟到的"退出了"、
## 还没处理的小块都带着旧的那一代，不认，碰不到新进程和新的切段（同 ScreenSampler 的 _gen）。
## 装好的版本（11-09）：耳朵目录里带着 uv.exe 和一份 Python，环境没装、或者更新换了 uv.lock，就先在后台 uv sync
## （numpy、pyaudiowpatch、livekit，几十 MB），装好再起；装的时候 installing() 为真。没成就这次不再试，下次启动再试。
## Python 用安装包带的、不让 uv 自己下：uv 下 Python 时建的目录联接，有的电脑走不了（RedirectionGuard，os error 448）。

signal cut(pcm: PackedByteArray)  # 切好的一段：16 位单声道、Protocol.SOUND_RATE 的裸 PCM
signal mic(samples: PackedFloat32Array)  # 麦克风消过回声的一小块（-1～1 的采样）
signal installing_changed

const SCRIPT := "ears.py"
const PYTHON := ".venv/Scripts/python.exe"
const UV := "uv.exe"                  # 只有装好的版本有（scripts/release_client.py 拷进来）；从工程目录跑的自己 uv sync
const LOCK := "uv.lock"
const SYNCED := ".venv/synced.lock"   # 装成时那份 uv.lock 的副本，和现在的不一样就重装
const BUNDLED_PYTHON := "python/python.exe"  # 安装包带的 Python（scripts/release_client.py 的 EARS_PYTHON_DIR）
const QUIT_GRACE_MS := 100
const QUIT_POLL_MS := 10

var _pid := -1
var _stdio: FileAccess
var _thread: Thread
var _stderr_thread: Thread
var _gen := 0  # 第几个子进程：起、停都加一，旧进程线程迟到的回调不认
var _ready_to_hear := false
var _listening := false  # 电脑里放出来的那一路
var _mic := false  # 麦克风那一路
var _cutter := MicSense.Cutter.new()
var _seg_from := -1  # 正在攒的这一段从几点起（毫秒；没在攒是 -1）
var _taints: Array[int] = []  # 最近报的"名单里的程序在出声"的时刻（毫秒）
var _install_pid := -1
var _install_thread: Thread
var _install_failed := false


func running() -> bool:
	return _pid != -1


func installing() -> bool:
	return _install_thread != null


## 电脑里放出来的那一路、麦克风那一路开没开
func listening() -> bool:
	return _listening


func mic_on() -> bool:
	return _mic


## dir 是耳朵目录的绝对路径（工程目录跑是 client/ears，装好的是 exe 旁边的 ears）
func start(dir: String) -> void:
	if running() or installing():
		return
	var python := dir.path_join(PYTHON)
	var uv := dir.path_join(UV)
	var stale := FileAccess.file_exists(uv) and \
		FileAccess.get_file_as_string(dir.path_join(SYNCED)) != FileAccess.get_file_as_string(dir.path_join(LOCK))
	if (stale or not FileAccess.file_exists(python)) and FileAccess.file_exists(uv) and not _install_failed:
		_install(dir)
		return
	if not FileAccess.file_exists(python):  # 装没成时旧环境还在（更新换了依赖）就先用旧的，连旧的都没有才听不了
		push_warning("[ears] 没装耳朵的环境（%s），桌面上听不了声音（麦克风、电脑里的）" % python)
		return
	var proc := OS.execute_with_pipe(python, [dir.path_join(SCRIPT), str(OS.get_process_id())])
	if proc.is_empty():
		push_error("[ears] 起不来")
		return
	_gen += 1
	_pid = proc.pid
	_stdio = proc.stdio
	_ready_to_hear = false
	_restart_cut()  # 新进程从新的一段切起：旧进程攒到一半的不接上
	_stderr_thread = Thread.new()
	_stderr_thread.start(_read_stderr.bind(proc.stderr))
	_thread = Thread.new()
	_thread.start(_read_loop.bind(_stdio, _gen))
	print("[ears] 起了，等它开好回环录音")


## 请子进程退出，过了宽限再结束它。之后它迟到的回调都不认。
func stop() -> void:
	_gen += 1
	if _pid != -1:
		_write({"cmd": "quit"})
		var until := Time.get_ticks_msec() + QUIT_GRACE_MS
		while OS.is_process_running(_pid) and Time.get_ticks_msec() < until:
			OS.delay_msec(QUIT_POLL_MS)
		if OS.is_process_running(_pid):
			OS.kill(_pid)
		_pid = -1
	_join()
	_ready_to_hear = false
	_restart_cut()


## 读子进程的线程收尾（子进程没了它就退出），清掉管道
func _join() -> void:
	if _thread != null:
		_thread.wait_to_finish()
		_thread = null
	if _stderr_thread != null:
		_stderr_thread.wait_to_finish()
		_stderr_thread = null
	_stdio = null


## 电脑里放出来的听 / 不听：不听时子进程不交这一路，攒到一半的这一段丢掉
func set_listening(on: bool) -> void:
	if on == _listening:
		return
	_listening = on
	_restart_cut()
	_tell()


## 麦克风开 / 关（MicEars 开关来源时调）：关着时子进程不开麦克风
func set_mic(on: bool) -> void:
	if on == _mic:
		return
	_mic = on
	_tell()


## 告诉子进程现在两路各开没开（还没开好的等它报 ready 时再说）
func _tell() -> void:
	if _ready_to_hear:
		_write({"cmd": "listen", "mic": _mic, "computer": _listening})


## 名单里的程序正在出声：和这一刻挨着的那一段不要
func taint() -> void:
	_taints.append(Time.get_ticks_msec())


func _exit_tree() -> void:
	stop()
	if installing():
		OS.kill(_install_pid)  # 装到一半：下次启动 uv sync 接着装
		_install_thread.wait_to_finish()
		_install_thread = null


func _install(dir: String) -> void:
	var args := ["sync", "--frozen", "--quiet", "--no-cache", "--no-python-downloads",
		"--python", dir.path_join(BUNDLED_PYTHON), "--directory", dir]
	var proc := OS.execute_with_pipe(dir.path_join(UV), args)
	if proc.is_empty():
		push_error("[ears] 装耳朵的 uv 起不来")
		_install_failed = true
		return
	_install_pid = proc.pid
	_install_thread = Thread.new()
	_install_thread.start(_install_loop.bind(proc, dir))
	print("[ears] 没装环境，开始装（uv sync）")
	installing_changed.emit.call_deferred()  # start 多半是在刷新界面时调的，别在里面再刷一遍


## 工作线程：读完 uv 的报错输出（--quiet 时只有出错才写），等它退出
func _install_loop(proc: Dictionary, dir: String) -> void:
	var stderr: FileAccess = proc.stderr
	var tail := PackedStringArray()
	while stderr.is_open() and stderr.get_error() == OK:
		var line := stderr.get_line().strip_edges()
		if line != "":
			tail.append(line)
	while OS.is_process_running(proc.pid):
		OS.delay_msec(200)
	_install_done.call_deferred(OS.get_process_exit_code(proc.pid), "\n".join(tail.slice(-10)), dir)


func _install_done(code: int, tail: String, dir: String) -> void:
	if _install_thread == null:  # 退出时已经杀掉、收过了
		return
	_install_thread.wait_to_finish()
	_install_thread = null
	_install_pid = -1
	if code == 0:
		var lock := FileAccess.get_file_as_string(dir.path_join(LOCK))
		var f := FileAccess.open(dir.path_join(SYNCED), FileAccess.WRITE)
		if f == null:
			_install_failed = true  # 不然每次都当没装好、再装一遍
			push_error("[ears] 装好了，但记不下装的哪一版：%s" % error_string(FileAccess.get_open_error()))
		else:
			f.store_string(lock)
			f.close()
		print("[ears] 环境装好了")
	else:
		_install_failed = true
		push_error("[ears] 装耳朵没成（uv 退出码 %d），这次不再试：%s" % [code, tail])
	installing_changed.emit()


func _write(msg: Dictionary) -> void:
	if _stdio != null and _stdio.is_open():
		_stdio.store_line(JSON.stringify(msg))
		_stdio.flush()


## 工作线程：读子进程的 stdout，一行一行交回主线程（带着是哪一代）
func _read_loop(stdio: FileAccess, gen: int) -> void:
	while stdio.is_open() and stdio.get_error() == OK:
		var line := stdio.get_line().strip_edges()
		if line.begins_with("{"):
			_on_line.call_deferred(gen, line)
	_on_gone.call_deferred(gen)


func _read_stderr(stderr: FileAccess) -> void:
	while stderr != null and stderr.is_open() and stderr.get_error() == OK:
		var line := stderr.get_line().strip_edges()
		if not line.is_empty():
			push_warning.call_deferred("[ears] %s" % line)


func _on_line(gen: int, line: String) -> void:
	if gen != _gen:  # 停掉了的旧进程交回来的：不喂给现在的切段，也不当现在的进程开好了
		return
	Probe.count("耳朵")
	var msg = JSON.parse_string(line)
	if not msg is Dictionary:
		return
	if msg.get("ready", false):
		_ready_to_hear = true
		print("[ears] 准备好了")
		_tell()
	elif msg.has("mic"):
		if _mic:
			mic.emit(samples_of(Marshalls.base64_to_raw(str(msg["mic"]))))
	elif msg.has("pcm"):
		if _listening:
			feed(samples_of(Marshalls.base64_to_raw(str(msg["pcm"]))), Time.get_ticks_msec())
	elif msg.has("quiet"):
		if _listening:
			var quiet := PackedFloat32Array()
			quiet.resize(clampi(int(msg["quiet"]), 0, Protocol.SOUND_RATE))
			feed(quiet, Time.get_ticks_msec())
	elif msg.has("error"):
		push_warning("[ears] %s" % msg["error"])


## 交回来的一小块（Protocol.SOUND_RATE 单声道）喂给切段的：切好的一段和名单程序出声的时刻挨着就不要，不然经 cut 交出去。
## now_ms 是这一小块到的时刻（测试直接喂）
func feed(samples: PackedFloat32Array, now_ms: int) -> void:
	for event in _cutter.feed(samples):
		if event[0] == MicSense.Cutter.HELD:  # 攒着的这一段多长：头一回报的时候往前推出它从几点起；0 是丢掉了
			if event[1] > 0.0 and _seg_from < 0:
				_seg_from = now_ms - int(event[1] * 1000.0)
			elif event[1] == 0.0:
				_seg_from = -1
			continue
		if event[0] != MicSense.Cutter.DONE:
			continue
		var pcm: PackedByteArray = event[1]
		var from_ms := _seg_from if _seg_from >= 0 else now_ms - int(pcm.size() * 1000.0 / (Protocol.SOUND_RATE * 2))
		_seg_from = -1
		if tainted(from_ms, now_ms):
			print("[ears] 这一段有名单里的程序在出声，不要")
			continue
		cut.emit(pcm)


## from_ms～to_ms 这一段里有没有名单程序在出声：助手每 2 秒报一次，报的时刻往前 EARS_TAINT_SLACK_SECONDS 都算在出声
func tainted(from_ms: int, to_ms: int) -> bool:
	var slack := int(UiStyle.EARS_TAINT_SLACK_SECONDS * 1000)
	while not _taints.is_empty() and _taints[0] < to_ms - slack - Protocol.SOUND_MAX_SECONDS * 2000:
		_taints.pop_front()  # 早得挨不上任何一段了
	for t in _taints:
		if t >= from_ms and t - slack <= to_ms:
			return true
	return false


## 16 位单声道小端的裸 PCM 转成 -1～1 的采样
static func samples_of(pcm: PackedByteArray) -> PackedFloat32Array:
	var out := PackedFloat32Array()
	out.resize(pcm.size() / 2)
	for i in out.size():
		out[i] = pcm.decode_s16(i * 2) / 32768.0
	return out


func _restart_cut() -> void:
	_cutter = MicSense.Cutter.new()
	_seg_from = -1


## 子进程自己退出了（读它的线程读到头）：只认现在这一代的
func _on_gone(gen: int) -> void:
	if gen != _gen:
		return
	push_warning("[ears] 子进程退出了，桌面上听不了声音（麦克风、电脑里的）")
	_gen += 1
	if _pid != -1 and OS.is_process_running(_pid):  # 关了 stdout 却还没退的，也收掉
		OS.kill(_pid)
	_pid = -1
	_join()
	_ready_to_hear = false
	_restart_cut()
