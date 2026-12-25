class_name Mouth
extends Node
## 她的话在这台出来（交接文档 bubble 的 voice、spoken / dropped、hush）：桌面、手机共用的那一份规矩。
## 按收到的先后一条条"放"：只有字的，显示出来就算放完；带语音的、他那头放着她的声音时，显示出来、放出声，放完才算；
## 他关了"她的声音"，出声说的只出字（标一个划掉的小喇叭）、显示出来就算；正放着时他关了，就此停下、算放完。
## 身体知道他关了时不念、只发字，那条带 muted（也标小喇叭）；关的那一下还在路上的，带着语音来，这里照样只出字。
## 放完一条回 spoken。他插话（hush）：还没开始放的丢掉、不显示，按收到的先后回 dropped；正在放的那条放完照样回 spoken。
## 断线、开隐私模式（clear）：没放的、正在放的都不放了，也不回（身体那边当场算成不确定）。
## 语音解不开的当只有字。字也没有的出不了，不回，身体到点记不确定。
## 出声期间（放完再留 VOICE_TAIL_SECONDS）busy。手机用 VoiceOut 的 busy 管喇叭回声，桌面由耳朵消回声。
## 他正按着说话（waiting，手机的按住说话）：新的先不出，等他说完再接着出；正放着的那条由那台自己先停住、之后接着放。
##
## 不认识界面和放声音的东西：每台给一个出口（outlet），有这三样——
##   show_text(part: Dictionary, muted: bool)       显示一条只有字的（muted：她出声说了、他那头不放她的声音）
##   start_voice(part: Dictionary, stream: AudioStream)  显示一条念了的、开始放出声；放完那台调 finished(part["id"])
##   stop_voice()                                   停下正在放的那条（这时不用再调 finished）
## part 是 {id, text, expression, motion}。桌面的出口是气泡、形象和一个放声音的（src/app/desk_outlet.gd），
## 手机的是消息列表和 VoiceOut（src/eye/eye.gd）。

signal spoken(id: String)
signal dropped(ids: Array)
signal busy_changed(on: bool)

var outlet: Object
## 他那头放不放她的声音。正放着时他关了：这条就此停下、算放完（字已经显示了）
var play_voice := true:
	set(on):
		play_voice = on
		if not on and not _now.is_empty():
			var id: String = _now["id"]
			outlet.stop_voice()
			finished(id)

## 他正在说：排着的先不出（正放着的不归这里管）。说完了从排着的第一条接着出
var waiting := false:
	set(on):
		waiting = on
		if not on:
			_next()

var _queue: Array = []  # 还没开始放的：{id, text, expression, motion, voice, muted}
var _now := {}  # 正在放出声的那条（只有字的不停留）
var _busy := false
var _quiet_at_ms := 0


## 收下她的一段（bubble）：排进队里，轮到了就放。muted：本来要念、他在这台关了她的声音（身体只发了字）
func add(id: String, text: String, expression: String, motion: String, voice: Dictionary, muted := false) -> void:
	_queue.append({"id": id, "text": text, "expression": expression, "motion": motion, "voice": voice, "muted": muted})
	_next()


## 他插话了：还没开始放的丢掉，回 dropped（按收到的先后）；正在放的放完照样回 spoken
func hush() -> void:
	var ids: Array = []
	for part in _queue:
		if str(part["id"]) != "":
			ids.append(part["id"])
	_queue.clear()
	if not ids.is_empty():
		dropped.emit(ids)


## 断线、开隐私模式：没放的、正在放的都不放了，也不回
func clear() -> void:
	_queue.clear()
	if not _now.is_empty():
		_now = {}
		outlet.stop_voice()
		_quiet()


## 出口说正在放的那条放完了（放到头）。不是正在放的那条（早就停了、重播的）不理
func finished(id: String) -> void:
	if _now.is_empty() or str(_now["id"]) != id:
		return
	_now = {}
	spoken.emit(id)
	_quiet()
	_next()


func is_busy() -> bool:
	return _busy


## 没在说、也没有排着的（手机这时才重播点的那条）
func is_idle() -> bool:
	return _now.is_empty() and _queue.is_empty()


## 消息里的 voice 解成能放的声音；格式不认、解不开是 null
static func decode(voice: Dictionary) -> AudioStream:
	var data = voice.get("data")
	if str(voice.get("format", "")) != Protocol.VOICE_FORMAT or not data is String:
		return null
	var raw := Marshalls.base64_to_raw(data)
	if raw.size() < 12 or raw.slice(0, 4).get_string_from_ascii() != "RIFF":
		return null
	var stream := AudioStreamWAV.load_from_buffer(raw)
	if stream == null or stream.get_length() <= 0.0:
		return null
	return stream


func _next() -> void:
	while _now.is_empty() and not _queue.is_empty() and not waiting:
		var item: Dictionary = _queue.pop_front()
		var voice: Dictionary = item["voice"]
		var part := {"id": item["id"], "text": item["text"], "expression": item["expression"], "motion": item["motion"]}
		var stream: AudioStream = null
		if not voice.is_empty():
			stream = decode(voice)
			if stream == null:
				push_warning("[mouth] 收到一条放不了的语音（格式 %s），只出字" % str(voice.get("format", "?")))
		if stream != null and play_voice:
			_now = part
			if not _busy:
				_busy = true
				busy_changed.emit(true)
			outlet.start_voice(part, stream)
			return
		if str(part["text"]) == "":
			push_warning("[mouth] 收到一条没有字、也放不了声的，这台出不了")
			continue  # 不回 spoken、也不回 dropped（dropped 只答身体的 hush）：身体到点照实算不确定
		outlet.show_text(part, bool(item["muted"]) or stream != null)  # 本来要念的才标小喇叭
		spoken.emit(part["id"])


func _quiet() -> void:
	_quiet_at_ms = Time.get_ticks_msec() + int(UiStyle.VOICE_TAIL_SECONDS * 1000.0)


func _process(_delta: float) -> void:
	if _busy and _now.is_empty() and Time.get_ticks_msec() >= _quiet_at_ms:
		_busy = false
		busy_changed.emit(false)
