class_name MicSense
extends Node
## 麦克风（手机、桌面都用）：通话里声音那一路通着时才录（她开着听、他开着麦克风，Picker.wants_sound）。
## 声音从哪来分两种（都交 Protocol.SOUND_RATE 的单声道，开、关、取三样）：桌面是耳朵子进程录的、消过回声的那一路
## （mic_ears.gd，要先给 ears），安卓是系统的录音（mic_android.gd：Godot 在安卓上的麦克风开久了会崩，11-23）。
## 这里按音量切：只留有声音的一段（前后各留一点），静下来就切出一段；
## 一直有声音就满 Protocol.SOUND_MAX_SECONDS 切一段。安静时什么都不交。写字、判断在身体那边（经 Picker 问），这里只录、只切。
## 不碰连接：切好的一段（16 位单声道裸 PCM）经 cut 交出去。不听的时候不开麦克风。

## 切好的一段：16 位单声道、Protocol.SOUND_RATE 的裸 PCM。more：这一段是说满上限切开的，他还在说；静下来才切的为假
signal cut(pcm: PackedByteArray, more: bool)
signal recording_changed(on: bool)  # 正在录一段（过了线、开了一段，到切下来或者不要了为止；他停下以后还要等静够了才切）
signal level_changed(level: float)  # 现在的音量，0～1（界面上看得出麦克风活着）
signal alive_changed(alive: bool)  # 开着听时有没有数据进来变了（报给身体的"开着麦克风"照这个，见 alive）

const PERMISSION := "android.permission.RECORD_AUDIO"

var _listening := false
var _muted := false
var _recording := false
var _waiting_permission := false
var _source: Node  # 声音从哪来（头一次开着听时才建）：桌面 MicEars，安卓 MicAndroid；都有 open、close、take
var _running := false  # 来源开着
var _cutter := Cutter.new()
var ears: Ears  # 桌面：麦克风从这个耳朵子进程来（app 建好就给）
## 麦克风活着没有：开着听、却 MIC_DEAD_SECONDS 一直没有数据进来（没插麦克风、设备打不开，11-20 桌面上碰到的），
## 或者没给录音权限，就是 false。静音也有数据（全是 0），所以不会被当成死的。不听的时候留着上次知道的，
## 死着、还开着听时每 MIC_RETRY_SECONDS 重开一次来源，有数据进来才变回 true
var alive := true
var _heard_ms := -1  # 最近一次有数据进来（或者刚开）的时刻
var _retry_ms := -1  # 最近一次开来源的时刻


func _ready() -> void:
	get_tree().on_request_permissions_result.connect(_on_permission)


func is_listening() -> bool:
	return _listening


## 听 / 不听。开着时才占着麦克风；关掉时攒着的那一段不要了
func set_listening(on: bool) -> void:
	if on == _listening:
		return
	_listening = on
	if not on:
		_close()
		return
	if OS.get_name() == "Android" and not PERMISSION in OS.get_granted_permissions():
		_waiting_permission = true
		OS.request_permissions()  # 结果从 on_request_permissions_result 回来
		return
	_open()


## 先别收（她的语音正在这台放出来，11-14：不然她听见的是自己）。这期间录到的丢掉；攒到一半的那一段留着，之后接着攒
func set_muted(on: bool) -> void:
	if on == _muted:
		return
	_muted = on
	if on:
		level_changed.emit(0.0)
		_set_recording(false)  # 攒到一半的留着，接着收时再亮


func _on_permission(permission: String, granted: bool) -> void:
	if permission != PERMISSION:
		return
	if granted and OS.get_name() == "Android":
		MicAndroid.stop_engine_input()  # 不管是谁要的权限：给了的那一下 Godot 自己开了一路录音，关掉
	if not _waiting_permission:
		return
	_waiting_permission = false
	if granted and _listening:
		_open()
	elif not granted:
		push_warning("[mic] 没给录音权限，她听不到这边的声音")
		_set_alive(false)


func _open() -> void:
	if _source == null:
		_source = MicAndroid.new() if OS.get_name() == "Android" else MicEars.new(ears)
		add_child(_source)
	_cutter = Cutter.new()
	_source.open()
	_running = true
	_heard_ms = Time.get_ticks_msec()
	_retry_ms = _heard_ms


## 不听了：alive 不动，留着上次知道的（关的时候改成"好的"会让 app 报一次"他开了麦克风"、把她叫醒，其实什么都没变）
func _close() -> void:
	_waiting_permission = false
	_running = false
	if _source != null:
		_source.close()
	level_changed.emit(0.0)
	_set_recording(false)


func _process(_delta: float) -> void:
	if not _running:
		return
	var samples: PackedFloat32Array = _source.take()
	var now := Time.get_ticks_msec()
	watch(samples.size(), now)
	if not alive and samples.is_empty() and now - _retry_ms >= int(UiStyle.MIC_RETRY_SECONDS * 1000.0):
		_source.open()  # 死着、还开着听：重开一次看看好了没有（alive 等真有数据进来才变）
		_retry_ms = now
	if _muted or samples.is_empty():  # 先别收的这段时间取回来的不要
		return
	take(_cutter.feed(samples))


## 切段交回来的几件事（Cutter.feed）：音量、正在攒的一段、切好的一段（测试直接喂）
func take(events: Array) -> void:
	for event in events:
		match event[0]:
			Cutter.LEVEL:
				level_changed.emit(clampf(event[1] / UiStyle.MIC_LEVEL_FULL, 0.0, 1.0))
			Cutter.HELD:
				_set_recording(event[1] > 0.0)  # 0 是这一段不要了（响了一下）
			Cutter.DONE:
				_set_recording(false)
				cut.emit(event[1], event[2])


func _set_recording(on: bool) -> void:
	if on == _recording:
		return
	_recording = on
	recording_changed.emit(on)


## 这一帧进来了几个采样：有就是活着；开着听、MIC_DEAD_SECONDS 一直没有就当它死了（测试直接喂）
func watch(frames: int, now_ms: int) -> void:
	if frames > 0:
		_heard_ms = now_ms
		_set_alive(true)
	elif _heard_ms >= 0 and now_ms - _heard_ms > int(UiStyle.MIC_DEAD_SECONDS * 1000.0):
		_set_alive(false)


func _set_alive(on: bool) -> void:
	if on == alive:
		return
	alive = on
	if not on:
		push_warning("[mic] 开着听却一直没有声音进来（没插麦克风、设备打不开？），照实报给身体没开麦克风")
	alive_changed.emit(on)


## 按音量切段（不碰麦克风，测试直接喂采样）。喂进去 SOUND_RATE 的单声道采样，交回这期间发生的事：
## [LEVEL, 这一小块的均方根]、[HELD, 攒着的这一段多长（秒）]、[DONE, 打好的一段（16 位 PCM）, 是不是说满上限切开的]。
class Cutter:
	const LEVEL := 0
	const HELD := 1
	const DONE := 2

	var _block := PackedFloat32Array()  # 还没凑满一小块的
	var _pre: Array[PackedByteArray] = []  # 没在攒时最近的几小块：有声音了接在前面，开头不被切掉
	var _seg := PackedByteArray()  # 正在攒的一段
	var _in_seg := false
	var _voiced := 0.0  # 这一段里有声音的时间
	var _silence := 0.0  # 这一段末尾已经静了多久

	func feed(samples: PackedFloat32Array) -> Array:
		var events := []
		var size := int(Protocol.SOUND_RATE * UiStyle.MIC_BLOCK_SECONDS)
		_block.append_array(samples)
		var at := 0
		while _block.size() - at >= size:
			_take(_block.slice(at, at + size), events)
			at += size
		_block = _block.slice(at)
		return events

	func _take(block: PackedFloat32Array, events: Array) -> void:
		var sum := 0.0
		var pcm := PackedByteArray()
		pcm.resize(block.size() * 2)
		for i in block.size():
			sum += block[i] * block[i]
			pcm.encode_s16(i * 2, int(clampf(block[i], -1.0, 1.0) * 32767.0))
		var level := sqrt(sum / block.size())
		var loud := level >= UiStyle.MIC_LEVEL_MIN
		events.append([LEVEL, level])
		if not _in_seg:
			if not loud:
				_pre.append(pcm)
				if _pre.size() > roundi(UiStyle.MIC_PAD_SECONDS / UiStyle.MIC_BLOCK_SECONDS):
					_pre.pop_front()
				return
			_in_seg = true
			_voiced = 0.0
			_silence = 0.0
			_seg = PackedByteArray()
			for early in _pre:
				_seg.append_array(early)
			_pre.clear()
		_seg.append_array(pcm)
		if loud:
			_voiced += UiStyle.MIC_BLOCK_SECONDS
			_silence = 0.0
		else:
			_silence += UiStyle.MIC_BLOCK_SECONDS
		var bytes_per_second := Protocol.SOUND_RATE * 2
		var seconds := _seg.size() / float(bytes_per_second)
		if _silence >= UiStyle.MIC_SILENCE_SECONDS:  # 说完了：末尾的静只留一点
			var cut := int((_silence - UiStyle.MIC_PAD_SECONDS) * bytes_per_second) & ~1
			_finish(_seg.slice(0, _seg.size() - cut), false, events)
		elif seconds >= Protocol.SOUND_MAX_SECONDS:  # 一直有声音：到上限先送一段，他还在说
			_finish(_seg, true, events)
		else:
			events.append([HELD, seconds])

	func _finish(pcm: PackedByteArray, more: bool, events: Array) -> void:
		_in_seg = false
		_seg = PackedByteArray()
		if _voiced >= UiStyle.MIC_VOICED_MIN_SECONDS:
			events.append([DONE, pcm, more])
		else:  # 响了一下（碰到手机、关门）：不送
			events.append([HELD, 0.0])
