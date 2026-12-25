class_name VoiceOut
extends Node
## 手机上她的语音放出来（11-14，协议见交接文档 bubble 的 voice）：一次放一条，放什么、什么时候放由共用的嘴定
## （src/app/mouth.gd，按收到的先后一条条说，放完回"说了"；eye.gd 是手机的出口）；点哪条重播哪条（这时没在说别的才放）。
## 出声期间（放完后再多留 VOICE_TAIL_SECONDS）busy 是 true：麦克风这期间不收，不然她听见的是自己。
## 只管放，不知道界面；语音留在内存里（给重播用），跟着消息列表丢。

signal playing_changed(id: int)  # 现在在放哪条；NONE 是没在放
signal busy_changed(on: bool)
signal done(id: int)  # 这一条放完了（放到头、或者被停掉）

const NONE := -1

var _player: AudioStreamPlayer
var _streams := {}  # id -> AudioStream
var _now := NONE
var _busy := false
var _quiet_at_ms := 0  # 放完了：到这一刻才算静下来
var _next_id := 0


func _ready() -> void:
	_player = AudioStreamPlayer.new()
	add_child(_player)
	_player.finished.connect(_on_finished)


## 收下一条（先不放），返回它的编号
func keep(stream: AudioStream) -> int:
	var id := _next_id
	_next_id += 1
	_streams[id] = stream
	return id


## 放这一条（正在放的先停掉）。没有这一条返回 false
func play(id: int) -> bool:
	if not _streams.has(id):
		return false
	if _now != NONE:
		var was := _now
		_now = NONE
		_player.stop()
		done.emit(was)
	_now = id
	_player.stream = _streams[id]
	_player.stream_paused = false
	_player.play()
	_quiet_at_ms = 0
	if not _busy:
		_busy = true
		busy_changed.emit(true)
	playing_changed.emit(_now)
	return true


## 现在在放哪条；没在放是 NONE
func playing() -> int:
	return _now


## 这一条不留了（消息列表丢掉了它）；正在放的停掉
func forget(id: int) -> void:
	_streams.erase(id)
	if _now == id:
		_player.stop()
		_on_finished()


## 先停住 / 接着放（他按住说话时）：停住的那条不算放完，接着放是从停下的地方往后
func pause(on: bool) -> void:
	_player.stream_paused = on


## 全停（退到后台）
func stop() -> void:
	if _now != NONE:
		_player.stop()
		_on_finished()


func _on_finished() -> void:
	var was := _now
	_now = NONE
	_quiet_at_ms = Time.get_ticks_msec() + int(UiStyle.VOICE_TAIL_SECONDS * 1000.0)
	playing_changed.emit(NONE)
	if was != NONE:
		done.emit(was)


func _process(_delta: float) -> void:
	if _busy and _now == NONE and Time.get_ticks_msec() >= _quiet_at_ms:
		_busy = false
		busy_changed.emit(false)
