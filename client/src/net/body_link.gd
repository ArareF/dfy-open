class_name BodyLink
extends Node
## 与身体的 WebSocket 连接（协议第 2 版）：Bearer 握手、退避重连、消息编解码、say 的 ack 与重发、隐私模式、
## 替客户端问判断和写字（ask / answer）。只管连接和消息，不知道形象和界面；收到的消息转成信号发出。
## 隐私模式开着时不发 presence / say / give / scene / knock / ask（协议：这台对它来说不存在），
## 路上来的她的话、正在输入、动作、框一块也不出（bubble / typing / pose / point 不转成信号）。
## 桌面和手机的 hello 都带 speech（这台能出她的话、放她的声音）；桌面带形象的动作清单。
## 手机（set_phone）：没有形象，hello 不带动作清单、带 camera，不发 presence（开着应用、连上就算他在跟前）。

signal link_up
signal link_down
## 被同名设备的新连接顶掉：不再自动重连（否则两个同名实例会无限互相顶），改了设置后 configure 才重新连
signal replaced
signal ack_received(id: String)
signal say_dropped(id: String)  # 身体拒收了，或换了服务器地址，停止重发
signal knock_rejected(reason: String)  # 身体没收这次敲门（没亮信号、开着隐私模式）
signal history_received(lines: Array)
signal knock_result_received(result: String)
signal here_received(on: bool)
signal state_received(awake: bool, activity: String, voice: bool, scene: String)  # voice：她现在出声说（不是打字）；scene：她不在这台时屋里画哪种样子
signal typing_received(on: bool)
## 她的一段话：id 是气泡编号（放完回 spoken）；voice 是念好的那段（{format, data}），没念是空的；
## muted 是本来要念、他在这台关了"放她的声音"，只有字
signal bubble_received(id: String, text: String, expression: String, motion: String, voice: Dictionary, muted: bool)
signal hush_received  # 他插话了：还没开始放的先别放
signal pose_received(action: String, seconds: float)
signal point_received(box: Array, seconds: float)  # 框出一块：左、上、右、下，最近送去的那张主图的百分比
signal call_received(on: bool, see: bool, hear: bool, min_gap: int, max_gap: int)  # 开 / 关通话；see / hear 是她那头收不收画面、声音，min_gap / max_gap 是节奏（秒）
signal look_received(req: String, notes: bool)  # 要一份当下的；notes 为假是这一份不带攒着的字
signal saw_received(id: String)  # 她看到了通话里挑出来送的这一份

## 身体消息里可能带念好的语音，scene 也可能到 8MB 的 base64，缓冲区要放大
const BUFFER_BYTES := 16 * 1024 * 1024
## 退出时等关闭帧发出去的最长时间
const SHUTDOWN_FLUSH_MS := 500
## 问了这么久身体还没回 answer 的当没问成（身体那边问一道最多几十秒）
const ASK_GIVE_UP_MS := 90 * 1000

var _url := ""
var _token := ""
var _device := ""
var _hello_actions := {}
var _phone := false  # 手机：没有形象，不发 presence
var _gives := {}  # 他那头给什么（give）：连上、变了时报给身体；还没定过是空的
var _presence := false
var _privacy := false
var _pending_says := {}  # id -> 要重发的 say（text、可能带 heard；不带图），按发送顺序；收到 ack 才删
var _say_started := {}  # id -> 他开口的时刻（毫秒）：每次发（重发也是）都按它现算 ago
var _asks := {}  # req -> {done: Callable(answer: Dictionary), at: 问的时刻（毫秒）}：等身体回 answer 的那几个
var _ask_times: Array[int] = []  # 最近一分钟里问过的时刻（毫秒）
var _ask_seq := 0

var _peer: WebSocketPeer
var _open := false
var _backoff := Protocol.RECONNECT_MIN_SECONDS
var _retry_at_ms := 0
var _replaced := false


## 地址、令牌或设备名变了就断开重连（设备名在 hello 里，改名等于换一台新设备）
func configure(url: String, token: String, device: String) -> void:
	if url == _url and token == _token and device == _device:
		return
	var changed_server := _url != "" and url != _url
	_url = url
	_token = token
	_device = device
	_replaced = false
	_drop_peer()
	if changed_server:  # 原地址未确认的私聊不能重发给新地址
		for id in _pending_says.keys():
			_drop_say(id)
	_backoff = Protocol.RECONNECT_MIN_SECONDS
	_retry_at_ms = 0


func set_hello_actions(actions: Dictionary) -> void:
	_hello_actions = actions


## 这台是手机：没有形象，hello 不带动作清单、带 camera，不发 presence（连上之前调）
func set_phone() -> void:
	_phone = true


func is_up() -> bool:
	return _open


## 他那头的开关：给不给画面（screen / camera / 空）、开没开麦克风、放不放她的声音、电脑里的声音给不给听（11-26，
## 没有麦克风的电脑也能给；手机没有这一路）。变了就报，连上时再报一次当前的
func send_give(image: String, sound: bool, voice: bool, computer := false) -> void:
	var next := {"image": image, "sound": sound, "voice": voice, "computer": computer}
	if next == _gives:
		return
	_gives = next
	if _open and not _privacy:
		_send(_give_msg())


func send_presence(on: bool) -> void:
	_presence = on
	if _open and not _privacy and not _phone:
		_send({"type": Protocol.T_PRESENCE, "on": on})


## 开：发 privacy on，之后不再发 presence / say / give / scene。关：发 privacy off，再补发当前 presence、give 和没 ack 的 say
func set_privacy(on: bool) -> void:
	if on == _privacy:
		return
	_privacy = on
	if on:
		_fail_asks("开了隐私模式")
	if not _open:
		return
	_send({"type": Protocol.T_PRIVACY, "on": on})
	if not on:
		_after_hello()


## 他当面说的一句：返回生成的 id；没连上时先存着，连上后发。image 是他说这句时这台的画面（{format, image}，
## 两头都开着画面那一路时才带），只跟着这一次发：断线、开过隐私模式后重发的只有字（中间他可能关了画面、改了名单）。
## heard 是对着麦克风说、听写出来的；more 是这一段说满上限被切开、他还在说（身体等下一段接上）。隐私模式下不发（界面已拦住）
## started：他开口的时刻（Time.get_ticks_msec()）；打的字不填，就是发出这一刻
## parts 是 Picker.say_parts 给的：当下的画面（image）、之前变化大的几张拼的小图（board）、攒着的字（notes）、
## 这段时间的声音写成的字（sound），都只跟这一次走（重连补发的只有字）
func send_say(text: String, parts := {}, heard := false, more := false, started := -1) -> String:
	if _privacy:
		push_warning("[net] 隐私模式开着，不发 say")
		return ""
	# 身体跨设备按编号去重，手机和桌面可能在同一秒发出各自的第一句。
	var id := Protocol.SAY_ID_PREFIX + Crypto.new().generate_random_bytes(Protocol.SAY_ID_BYTES).hex_encode()
	var msg := {"type": Protocol.T_SAY, "id": id, "text": text.left(Protocol.SAY_MAX_CHARS)}
	if heard:
		msg["heard"] = true
	if more:
		msg["more"] = true
	_pending_says[id] = msg.duplicate()
	if started >= 0:
		_say_started[id] = started
	msg = _said(id)
	for key in ["image", "board", "notes", "sound"]:
		if parts.has(key):
			msg[key] = parts[key]
	if _open:
		_send(msg)
	return id


## 要发的那句 say：开口的时刻记着的，带上那是几秒前（身体不信客户端的钟，只认"送来之前多久"）
func _said(id: String) -> Dictionary:
	var msg: Dictionary = _pending_says[id].duplicate()
	if _say_started.has(id):
		msg["ago"] = clampi((Time.get_ticks_msec() - int(_say_started[id])) / 1000, 0, Protocol.SAY_AGO_MAX)
	return msg


func _drop_say(id: String) -> void:
	_pending_says.erase(id)
	_say_started.erase(id)
	say_dropped.emit(id)


## 一份（Picker 在工作线程里用 scene_text 拼好的整条消息）。断线、隐私模式下不发：一份只发这一次
func send_scene_text(text: String) -> void:
	if _open and not _privacy:
		_peer.send_text(text)


## 一份要发的整条 scene 消息（JSON 文本）。不碰连接，工作线程里调（几 MB 的 base64 拼成文本要几十毫秒）
static func scene_text(payload: Dictionary) -> String:
	var msg := {"type": Protocol.T_SCENE}
	msg.merge(payload)
	return JSON.stringify(msg)


## 一条气泡放完了（字显示出来了、语音放完了）
func send_spoken(id: String) -> void:
	if _open and not _privacy and id != "":
		_send({"type": Protocol.T_SPOKEN, "id": id})


## 插话后没放的那几条（一条最多 DROPPED_MAX 个，一条都没有就不发）
func send_dropped(ids: Array) -> void:
	if not _open or _privacy:
		return
	for start in range(0, ids.size(), Protocol.DROPPED_MAX):
		_send({"type": Protocol.T_DROPPED, "ids": ids.slice(start, start + Protocol.DROPPED_MAX)})


## 要身体替客户端问一道判断、写一段字（what 是 Protocol.ASK_*，payload 是题要的东西）。done 收到身体的 answer
## （判断是 {yes}，写字是 {text, sound}，没成带 error）。同时在问的到了上限、一分钟里问够了、没连上、隐私模式下不问，
## 返回 false（调用方当这次没问，不等）
func ask(what: String, payload: Dictionary, done: Callable) -> bool:
	if not can_ask():
		return false
	_ask_seq += 1
	var req := "%s%d-%d" % [Protocol.ASK_ID_PREFIX, Time.get_ticks_msec(), _ask_seq]
	_asks[req] = {"done": done, "at": Time.get_ticks_msec()}
	_ask_times.push_back(Time.get_ticks_msec())
	var msg := {"type": Protocol.T_ASK, "req": req, "what": what}
	msg.merge(payload)
	_send(msg)
	return true


## 同时在问、还没回的有几个（Picker 据此给声音那一路留名额）
func asking() -> int:
	return _asks.size()


## 现在问不问得了：连着、没开隐私、同时在问的不到上限、一分钟里还没问够
func can_ask() -> bool:
	_expire_asks()
	var now := Time.get_ticks_msec()
	if not _open or _privacy or _asks.size() >= Protocol.ASK_BUSY_MAX:
		return false
	while not _ask_times.is_empty() and now - _ask_times[0] > 60000:
		_ask_times.pop_front()
	return _ask_times.size() < Protocol.ASK_PER_MINUTE


## 他敲门：桌面先亮 presence 再发，手机连上就算亮着；没连上、隐私模式下不发
func send_knock() -> void:
	if _open and not _privacy:
		_send({"type": Protocol.T_KNOCK})


## 他按 ↑：要最近的私聊（身体回 history）。没连上就算了
func request_history() -> void:
	if _open:
		_send({"type": Protocol.T_HISTORY})


## 退出前调：发 presence off（隐私模式下不发）并尽量把关闭帧送出去。
## 开发模式重启时 say_away 为 false：不说他走开，身体在宽限内看到同一台连回来就当没断过
func shutdown(say_away := true) -> void:
	if _open:
		if say_away and not _privacy and not _phone:
			_send({"type": Protocol.T_PRESENCE, "on": false})
		_peer.close()
		var deadline := Time.get_ticks_msec() + SHUTDOWN_FLUSH_MS
		while _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED and Time.get_ticks_msec() < deadline:
			_peer.poll()
			OS.delay_msec(10)
	_peer = null
	_open = false


## 问了太久（ASK_GIVE_UP_MS）没回的当没问成：先都拿出来，再一个个回调（回调里再问、再查名额都不碰这一批）
func _expire_asks() -> void:
	if _asks.is_empty():
		return
	var now := Time.get_ticks_msec()
	var stale: Array[Callable] = []
	for req in _asks.keys():
		if now - int(_asks[req]["at"]) > ASK_GIVE_UP_MS:
			stale.append(_asks[req]["done"])
			_asks.erase(req)
	for done in stale:
		done.call({"error": "身体一直没回"})


func _process(_delta: float) -> void:
	_expire_asks()  # 按自己的钟放弃：等着答案的那一路不会因为没人再问而一直卡着
	if _peer == null:
		if _url != "" and not _replaced and Time.get_ticks_msec() >= _retry_at_ms:
			_connect()
		return
	_peer.poll()
	match _peer.get_ready_state():
		WebSocketPeer.STATE_OPEN:
			if not _open:
				_on_open()
			while _peer != null and _peer.get_available_packet_count() > 0:
				_handle(_peer.get_packet().get_string_from_utf8())
		WebSocketPeer.STATE_CLOSED:
			var code := _peer.get_close_code()
			var reason := _peer.get_close_reason()
			print("[net] 连接关闭 code=%d reason=%s" % [code, reason])
			_drop_peer()
			if code == Protocol.CLOSE_REPLACED_CODE and reason == Protocol.CLOSE_REPLACED_REASON:
				_replaced = true
				push_warning("[net] 设备名「%s」在别处有了新连接，这里停止重连" % _device)
				replaced.emit()
				return
			_retry_at_ms = Time.get_ticks_msec() + int(_backoff * 1000)
			_backoff = minf(_backoff * 2.0, Protocol.RECONNECT_MAX_SECONDS)


func _connect() -> void:
	_peer = WebSocketPeer.new()
	_peer.inbound_buffer_size = BUFFER_BYTES
	_peer.outbound_buffer_size = BUFFER_BYTES
	_peer.handshake_headers = PackedStringArray([Protocol.AUTH_HEADER_PREFIX + _token])
	var err := _peer.connect_to_url(_url)
	if err != OK:
		push_error("[net] 连接 %s 失败：%s" % [_url, error_string(err)])
		_peer = null
		_retry_at_ms = Time.get_ticks_msec() + int(_backoff * 1000)
		_backoff = minf(_backoff * 2.0, Protocol.RECONNECT_MAX_SECONDS)


## 连上了（退避不在这里清零：hello 被拒、断开时照样越等越久，等身体收下 hello、回了 here 才从头来）
func _on_open() -> void:
	_open = true
	print("[net] 已连上 %s" % _url)
	# 协议：连上先发 hello；隐私模式开着就紧接着发 privacy on、别的都不发；
	# 否则发当前 presence（手机不发）、他那头给什么，再重发没收到 ack 的 say（id 不变，身体按 id 去重）
	if _phone:
		_send({"type": Protocol.T_HELLO, "version": Protocol.VERSION, "device": _device, "camera": true, "speech": true})
	else:
		_send({"type": Protocol.T_HELLO, "version": Protocol.VERSION, "device": _device, "actions": _hello_actions,
			"speech": true})
	if _privacy:
		_send({"type": Protocol.T_PRIVACY, "on": true})
	else:
		_after_hello()
	link_up.emit()


## hello 之后（或关掉隐私模式之后）补发的：presence、他那头给什么、没 ack 的 say（只有字，见 send_say）
func _after_hello() -> void:
	if not _phone:
		_send({"type": Protocol.T_PRESENCE, "on": _presence})
	if not _gives.is_empty():
		_send(_give_msg())
	for id in _pending_says:
		_send(_said(id))


func _give_msg() -> Dictionary:
	var msg := {"type": Protocol.T_GIVE}
	msg.merge(_gives)
	return msg


func _drop_peer() -> void:
	var was_open := _open
	if _peer != null and _peer.get_ready_state() != WebSocketPeer.STATE_CLOSED:
		_peer.close()
	_peer = null
	_open = false
	_fail_asks("断线了")
	if was_open:
		link_down.emit()


## 还在等的 ask 都当没问成（断线、关隐私模式时身体不会再回）
func _fail_asks(why: String) -> void:
	var waiting := _asks
	_asks = {}
	for req in waiting:
		(waiting[req]["done"] as Callable).call({"error": why})


func _send(msg: Dictionary) -> void:
	_peer.send_text(JSON.stringify(msg))


func _handle(raw: String) -> void:
	var msg = JSON.parse_string(raw)
	if not msg is Dictionary:
		push_warning("[net] 收到无法解析的消息：%s" % raw.left(200))
		return
	var kind := str(msg.get("type", ""))
	Probe.count(kind)
	if _privacy and kind in [Protocol.T_BUBBLE, Protocol.T_TYPING, Protocol.T_POSE, Protocol.T_POINT]:
		return  # 开了隐私模式，身体还没收到时路上来的：这台对她不存在，不出
	match kind:
		Protocol.T_ACK:
			var id := str(msg.get("id", ""))
			_pending_says.erase(id)
			_say_started.erase(id)
			ack_received.emit(id)
		Protocol.T_HERE:
			_backoff = Protocol.RECONNECT_MIN_SECONDS  # 身体收下了 hello（收下以后先发 here）：之后再断，重连从头等
			here_received.emit(bool(msg.get("on", false)))
		Protocol.T_STATE:
			state_received.emit(bool(msg.get("awake", true)), str(msg.get("activity", "")), bool(msg.get("voice", false)),
				str(msg.get("scene", "")))
		Protocol.T_TYPING:
			typing_received.emit(bool(msg.get("on", false)))
		Protocol.T_BUBBLE:
			var voice = msg.get("voice", {})
			bubble_received.emit(str(msg.get("id", "")), str(msg.get("text", "")), str(msg.get("expression", "")),
				str(msg.get("motion", "")), voice if voice is Dictionary else {}, msg.get("muted", false) == true)
		Protocol.T_HUSH:
			hush_received.emit()
		Protocol.T_POSE:
			pose_received.emit(str(msg.get("action", "")), float(msg.get("seconds", 0.0)))
		Protocol.T_POINT:
			var box = msg.get("box", [])
			if box is Array and box.size() == 4:
				point_received.emit(box, float(msg.get("seconds", Protocol.POINT_SECONDS)))
		Protocol.T_CALL:
			call_received.emit(bool(msg.get("on", false)), bool(msg.get("see", false)), bool(msg.get("hear", false)),
				_gap(msg.get("min_gap"), Protocol.CALL_MIN_GAP), _gap(msg.get("max_gap"), Protocol.CALL_MAX_GAP))
		Protocol.T_LOOK:
			look_received.emit(str(msg.get("req", "")), msg.get("notes", true) != false)
		Protocol.T_SAW:
			var id = msg.get("id", "")
			if id is String:
				saw_received.emit(id)
		Protocol.T_ANSWER:
			var req := str(msg.get("req", ""))
			var waiting = _asks.get(req)
			_asks.erase(req)
			if waiting is Dictionary:
				msg.erase("type")
				msg.erase("req")
				(waiting["done"] as Callable).call(msg)
		Protocol.T_REJECTED:
			var about := str(msg.get("about", "?"))
			var reason := str(msg.get("reason", "?"))
			push_warning("[net] 身体拒收 %s：%s" % [about, reason])
			# 拒收的 say 带着它的 id：删掉那一句，免得每次重连都重发；没带 id（id 本身坏了）的只记下
			var said := str(msg.get("id", ""))
			if about == Protocol.T_SAY and _pending_says.has(said):
				_drop_say(said)
			elif about == Protocol.T_KNOCK:
				knock_rejected.emit(reason)
		Protocol.T_KNOCK_RESULT:
			knock_result_received.emit(str(msg.get("result", "")))
		Protocol.T_HISTORY:
			var lines = msg.get("lines", [])
			history_received.emit(lines if lines is Array else [])
		_:
			push_warning("[net] 未知消息类型：%s" % raw.left(200))


## call 带的节奏（秒）：没带、不是正整数的用 fallback
static func _gap(value, fallback: int) -> int:
	if (value is int or value is float) and int(value) > 0:
		return int(value)
	return fallback
