class_name Eye
extends Control
## 手机端面对面那一层：这台是面对面的一台客户端，没有形象。
## 从摘要页点进来才有它（src/eye/phone.gd 建的），这时才连身体、才算他在这台；返回摘要页就断开、整个拆掉（shutdown）。
## 每次进来只有字：给不给画面、麦克风、她的声音三样都关着，他拨开哪样算哪样，不记到下一次。
## 他那头的开关报给身体（give）；她在这台、开着通话时（call），画面和声音交给
## Picker（src/senses/picker.gd）挑着送，两头都开着那一路才通。预览里看到的就是她看到的。
## 她说的话在这台出来：规矩在共用的嘴里（src/app/mouth.gd：按收到的先后一条条出，只有字的显示出来就回"说了"，
## 语音放完才回；他插话时还没开始的不出、回 dropped；退到后台、退出、断线时没出的不出也不回），
## 这里是手机的出口（消息列表、VoiceOut）。
## 从喇叭放的时候麦克风不收（插着耳机照常收；重播也算）。
## 他打的字、对着麦克风说的（Picker 判成对她说的）排在右边；没送到的点一下重发。
## 按住输入框说话（11-22，Dictation）：系统的听写边听边出字，显示在输入框里，松手整句当他说的话发出去（say，heard）；
## 按着的时候她的声音先停住、新的先不出，麦克风那一路也先不收，松手以后接着来。
## 她不在这台时上面一条写她在做什么，旁边一个敲门；输入照样能用。
## 摄像头开着时切去别的应用，这个应用缩成一个小窗（安卓的画中画，11-14），照常看、听、说；
## 真退到后台（锁屏、摄像头关着时切走）才关相机、停掉语音；小窗被划掉时系统直接销毁应用，什么都来不及做。
## 屏幕可以熄掉省电（ScreenRest，11-14）。
## 这里只管相机、麦克风、连接之间的事；样子在 EyeView，状态变了就喂给它，它上面点了什么经信号回来。

signal left  # 点了返回：回摘要页

var settings: Settings  # 进来前由 phone.gd 给：地址、令牌、设备名，用哪个摄像头
var _camera_on := false  # 他那头的三个开关：每次进来都关着
var _sound_on := false
var _voice_on := false
var _link: BodyLink
var _picker: Picker
var _camera: CameraSense
var _mic: MicSense
var _dictation: Dictation
var _holding := false  # 他正按着输入框说话
var _hold_at := 0  # 他按下输入框的时刻（毫秒）：听写那句当他开口的时刻送去
var _heard := ""  # 这一次按着到现在听出来的
var _her_loud := false  # 她的声音正从喇叭出来（麦克风先别收）
var _view: EyeView
var _voice: VoiceOut
var _rest: ScreenRest
var _audio: Object  # 安卓的 AudioManager（问声音是不是从耳机出去的）；别的平台是 null
var _replaced := false
var _paused := false  # 真退到后台了（不是小窗）
var _small := false  # 现在缩成了小窗
var _window_shape := Vector2i.ZERO  # 小窗现在按多宽比多高开的（跟着画面）
var _image := ""  # 现在报给身体的画面（give 的 image）：相机开成了才是 camera
var _grab_at := 0  # 下一次取一张画面的时刻（毫秒）
# 她那头
var _here := false  # 她在这台
var _awake := true
var _activity := ""
var _call := false  # 开着通话
var _see := false  # 通话里她那头收画面
var _hear := false  # 通话里她那头收声音
var _knock_ms := -1  # 敲了门、在等结果（敲的时刻）；没在等是 -1
var _history_asked := false
# 嘴（共用的规矩在 Mouth；这台是它的出口：show_text、start_voice、stop_voice）
var _mouth: Mouth
var _pop: BubblePop
var _saying := ""  # 嘴叫放的那条语音的气泡编号；没在放是空的
var _saying_voice := VoiceOut.NONE  # 它在 VoiceOut 里的编号


func _ready() -> void:
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	_view = EyeView.new()
	add_child(_view)
	_view.back_pressed.connect(func() -> void: left.emit())
	_view.camera_pressed.connect(_on_switch)
	_view.mic_pressed.connect(_on_mic)
	_view.speaker_pressed.connect(_on_speaker)
	_view.flip_pressed.connect(_on_side)
	_view.knock_pressed.connect(_knock)
	_view.typed.connect(_on_typed)
	_view.hold_started.connect(_on_hold)
	_view.hold_ended.connect(_on_release)
	_rest = ScreenRest.new()  # 排在界面后面：熄着时盖住它
	add_child(_rest)
	_view.rest_pressed.connect(_rest.enter)
	_rest.changed.connect(func(on: bool) -> void: _view.visible = not on)  # 熄着时底下的界面不用画

	_link = BodyLink.new()
	_link.set_phone()
	add_child(_link)
	_picker = Picker.new()
	_picker.link = _link
	_picker.change_min = UiStyle.CAMERA_CHANGE_MIN
	add_child(_picker)
	_picker.heard_him.connect(func(id: String, text: String) -> void: _view.messages.add_his(id, text, true))
	_picker.sound_pending.connect(_view.show_pending)  # 他那头的输入状态：画在麦克风按钮和预览上
	_picker.sound_lost.connect(_view.show_lost)
	_picker.picture_sent.connect(_view.show_sent)
	_picker.scene_seen.connect(_view.show_seen)
	_picker.picture_waiting.connect(_view.show_waiting)
	_camera = CameraSense.new()
	add_child(_camera)
	_camera.state_changed.connect(_refresh)
	_mic = MicSense.new()
	add_child(_mic)
	_mic.cut.connect(func(pcm: PackedByteArray, more: bool) -> void: _picker.sound(pcm, true, more))
	_mic.level_changed.connect(_view.show_level)
	_mic.recording_changed.connect(_view.show_recording)
	_mic.alive_changed.connect(func(_alive: bool) -> void: _refresh())  # 麦克风死了 / 活了（没给权限也算）：报给身体的跟着变
	_dictation = Dictation.new()
	add_child(_dictation)
	_dictation.heard.connect(func(text: String) -> void:
		_heard = text
		_view.show_heard(text))
	_dictation.done.connect(_on_dictated)
	_dictation.failed.connect(_on_dictation_failed)
	_view.set_can_hold(_dictation.available())
	_voice = VoiceOut.new()
	add_child(_voice)
	_voice.playing_changed.connect(_view.messages.set_playing)
	_voice.busy_changed.connect(_on_voice_busy)
	_voice.done.connect(_on_voice_done)
	_pop = BubblePop.new()
	add_child(_pop)
	_mouth = Mouth.new()
	_mouth.outlet = self
	_mouth.play_voice = _voice_on
	add_child(_mouth)
	_mouth.spoken.connect(func(id: String) -> void: _link.send_spoken(id))
	_mouth.dropped.connect(func(ids: Array) -> void: _link.send_dropped(ids))
	_view.messages.voice_pressed.connect(_replay)
	_view.messages.voice_dropped.connect(_voice.forget)
	_view.messages.resend.connect(_resend)

	_link.link_up.connect(_on_link_up)
	_link.link_down.connect(_on_link_down)
	_link.replaced.connect(func() -> void:
		_replaced = true
		_refresh())
	_link.here_received.connect(func(on: bool) -> void:
		_here = on
		if on:
			_knock_ms = -1
			_view.show_knock("", 0.0)
		_refresh())
	_link.state_received.connect(func(awake: bool, activity: String, _voice: bool, _scene: String) -> void:
		_awake = awake
		_activity = activity
		_refresh())
	_link.call_received.connect(_on_call)
	_link.look_received.connect(_picker.look)
	_link.saw_received.connect(_picker.saw)
	_link.bubble_received.connect(func(id: String, text: String, expression: String, motion: String, voice: Dictionary, muted: bool) -> void:
		if not _paused:
			_mouth.add(id, text, expression, motion, voice, muted))
	_link.hush_received.connect(_mouth.hush)
	_link.point_received.connect(_view.show_point)
	_link.ack_received.connect(_view.messages.his_acked)
	_link.say_dropped.connect(_view.messages.his_failed)
	_link.history_received.connect(_on_history)
	_link.knock_result_received.connect(_on_knock_result)
	_link.knock_rejected.connect(func(_reason: String) -> void:
		_knock_ms = -1
		_view.show_knock(UiStyle.EYE_TEXT_KNOCK_REJECTED))
	_link.configure(settings.url, settings.token, settings.device)
	_arm_window()
	if Engine.has_singleton("AndroidRuntime"):
		_audio = Engine.get_singleton("AndroidRuntime").getActivity().getSystemService("audio")
	_refresh()


func _notification(what: int) -> void:
	if _camera == null:
		return
	match what:
		NOTIFICATION_APPLICATION_PAUSED:
			_rest.leave()  # 熄着屏时切走、按了电源键：先把屏幕还给系统
			var small := _in_window()
			print("[eye] 退到后台：%s" % ("缩成小窗，接着看" if small else "停下"))
			if small:  # 照常看、听、说（相机被 Godot 停掉的那一下由 CameraSense 自己重开）
				return
			_paused = true  # 真退到后台：不拍了、不听了、不说了
			_stop_mouth()  # 先清掉排着的话，否则结束听写会放出来、回 spoken
			_drop_hold()
			_camera.stop()
			_refresh()
		NOTIFICATION_APPLICATION_RESUMED:
			_paused = false
			if _camera_on and _camera.state != CameraSense.State.RUNNING:  # 从小窗回来的相机一直开着
				_camera.start(settings.camera_front)
			_refresh()


## 按了返回键：熄着屏先亮回来。返回这一下用掉没有（没用掉的话 phone.gd 就回摘要页）
func back() -> bool:
	return _rest.leave()


## 回摘要页、退出应用前：断开、停下，之后这一层整个拆掉
func shutdown() -> void:
	print("[eye] 离开面对面")
	_rest.leave()
	# 先断开再停相机：停相机会报一次没给画面，连着时身体当他拨了开关（他只是走了）
	_link.shutdown()
	# 先停下再拆：相机还开着就退出，Godot 4.7.2 在收尾时会崩（11-14 真机上看到的，停了就不崩）
	_camera.stop()
	_mic.set_listening(false)
	_stop_mouth()
	_drop_hold()
	_dictation.shutdown()
	_camera_on = false
	_arm_window()


# ---- 他那头的开关 ----

## 给不给她画面
func _on_switch() -> void:
	_camera_on = not _camera_on
	if _camera_on:
		_camera.start(settings.camera_front)
	else:
		_camera.stop()
	_arm_window()
	_refresh()


func _on_mic() -> void:
	_sound_on = not _sound_on
	_refresh()


## 放不放她的声音。关了：正在放的停下（字照样在），之后来的语音只出字
func _on_speaker() -> void:
	_voice_on = not _voice_on
	_mouth.play_voice = _voice_on  # 关了：嘴里正放的那条停下、算说完
	if not _voice_on:
		_voice.stop()  # 重播的那条也停
	_refresh()


func _on_side() -> void:
	settings.camera_front = not settings.camera_front
	settings.save()
	if _camera_on:
		_camera.start(settings.camera_front)
	_refresh()  # 画面换了来源：她之前看到的、框的都对不上了，画面那一路从头来


## 摄像头开着时，切去别的应用就缩成小窗接着给她看；关着就照常退到后台
func _arm_window() -> void:
	if OS.get_name() == "Android":
		DisplayServer.pip_mode_set_auto_enter_on_background(_camera_on)


## 现在是不是缩成了小窗
func _in_window() -> bool:
	return OS.get_name() == "Android" and DisplayServer.is_in_pip_mode()


# ---- 连接 ----

## 连上了。第一次连上、列表还空着时要一次最近的对话，打开就看得到前面说到哪了
func _on_link_up() -> void:
	if not _history_asked and _view.messages.count() == 0:
		_history_asked = true
		_link.request_history()
	_refresh()


## 断了：她在不在、通话都不知道了（连回来身体会再说）；还没出来的话不出了（身体到点照实记不确定）
func _on_link_down() -> void:
	_here = false
	_call = false
	_see = false
	_hear = false
	_picker.set_call(false, false, false)
	_stop_mouth()
	_knock_ms = -1
	_view.show_knock("", 0.0)
	_refresh()


## 最近的对话（第一次连上时要的）：列表还空着才排进去；都是说过的，不回"说了"
func _on_history(lines: Array) -> void:
	if _view.messages.count() > 0:
		return
	var n := 0
	for line in lines:
		if not line is Dictionary or str(line.get("text", "")) == "":
			continue
		if str(line.get("who", "")) == "him":
			n += 1
			var id := "history-%d" % n
			_view.messages.add_his(id, str(line["text"]))
			_view.messages.his_acked(id)
		else:
			_view.messages.add_text(str(line["text"]))


## 她开 / 关通话、改了收什么
func _on_call(on: bool, see: bool, hear: bool, min_gap := Protocol.CALL_MIN_GAP, max_gap := Protocol.CALL_MAX_GAP) -> void:
	_call = on
	_see = on and see
	_hear = on and hear
	_picker.set_call(on, see, hear, min_gap, max_gap)
	_grab_at = 0  # 画面那一路新通了：马上取一张（第一张直接送）
	_refresh()


## 他打了一句：带上她这会儿看得到的画面和攒着的（通话开着才有）
func _on_typed(text: String) -> void:
	var id := _link.send_say(text, _picker.say_parts())
	if id != "":
		_view.messages.add_his(id, text)


## 按住了输入框：开始听写。她的声音先停住，新的先不出；麦克风那一路先不收（同一句话不走两条路）
func _on_hold() -> void:
	_holding = true
	_hold_at = Time.get_ticks_msec()
	_heard = ""
	_mouth.waiting = true
	_voice.pause(true)
	_mute()
	_dictation.start(settings.speech_lang)


## 松手了。send：叫听写停，整句从 _on_dictated 来；不发：听写不要了，原来打好的字留着
func _on_release(send: bool) -> void:
	if not _holding:
		return
	if send:
		_dictation.stop()
		return
	_dictation.cancel()
	_view.close_hold("", true)
	_end_hold()


## 听写交回了整句：当他说的话发出去（标着听写的），带上她这会儿看得到的画面
func _on_dictated(text: String) -> void:
	var full := _view.close_hold(text, false)
	_end_hold()
	if full == "":
		return
	var id := _link.send_say(full, _picker.say_parts(), true, false, _hold_at)  # 按下去那一刻是他开口的时刻
	if id != "":
		_view.messages.add_his(id, full, true)


## 听写没成（没给录音权限、识别出错）：已经听出来的留在输入框里，他还能改、能点发送
func _on_dictation_failed(why: String) -> void:
	push_warning("[eye] 按住说话没成：%s" % why)
	_view.close_hold(_heard, true)
	_end_hold()


## 退到后台、离开面对面时还按着：这一次不要了
func _drop_hold() -> void:
	if not _holding:
		return
	_dictation.cancel()
	_view.close_hold(_heard, true)
	_end_hold()


## 按住说话这一次完了：她的声音接着放，排着的接着出，麦克风那一路照常
func _end_hold() -> void:
	_holding = false
	_heard = ""
	_voice.pause(false)
	_mouth.waiting = false
	_mute()


## 点了没送到的那一句：照原样再发一次（对着麦克风说的照样标 heard）
func _resend(say_id: String, text: String, heard: bool) -> void:
	var id := _link.send_say(text, _picker.say_parts(), heard)
	if id != "":
		_view.messages.his_resent(say_id, id)


## 敲门：想她过来，来不来她定
func _knock() -> void:
	if not _link.is_up() or _here:
		return
	_link.send_knock()
	_knock_ms = Time.get_ticks_msec()
	_view.show_knock(UiStyle.TEXT_KNOCK_WAITING, UiStyle.KNOCK_TIMEOUT_SECONDS)


func _on_knock_result(result: String) -> void:
	_knock_ms = -1
	match result:
		Protocol.KNOCK_STAYED:
			_view.show_knock(UiStyle.EYE_TEXT_KNOCK_STAYED % _doing())
		Protocol.KNOCK_SAID:
			_view.show_knock(UiStyle.EYE_TEXT_KNOCK_SAID)
		Protocol.KNOCK_ASLEEP:
			_view.show_knock(UiStyle.EYE_TEXT_KNOCK_ASLEEP)
		Protocol.KNOCK_RESTING:
			_view.show_knock(UiStyle.EYE_TEXT_KNOCK_RESTING)
		_:  # 来了：随后有 here on
			_view.show_knock("", 0.0)


## 她在做什么的说法："在刷 B 站"、"在睡觉"
func _doing() -> String:
	if not _awake:
		return UiStyle.EYE_TEXT_ASLEEP
	if _activity == "" or _activity.begins_with("在"):
		return _activity
	return UiStyle.EYE_TEXT_DOING % _activity


# ---- 嘴（手机的出口） ----

## 嘴叫显示一条只有字的（muted：她出声说了、他关了她的声音，字前面标一个划掉的小喇叭）
func show_text(part: Dictionary, muted: bool) -> void:
	_view.messages.add_text(part["text"], muted)
	if _pop != null and str(part["text"]).strip_edges() != "":
		_pop.play()


## 嘴叫放一条语音：开始放时才排进消息里，放完（VoiceOut.done）告诉嘴
func start_voice(part: Dictionary, stream: AudioStream) -> void:
	_saying = part["id"]
	_saying_voice = _voice.keep(stream)
	_view.messages.add_voice(_saying_voice, part["text"], stream.get_length())
	_voice.play(_saying_voice)


## 嘴叫停下正放的那条（他关了她的声音、断线、退到后台）：不再告诉嘴放完
func stop_voice() -> void:
	var voice_id := _saying_voice
	_saying = ""
	_saying_voice = VoiceOut.NONE
	if _voice.playing() == voice_id:
		_voice.stop()


func _on_voice_done(voice_id: int) -> void:
	if voice_id != _saying_voice or _saying == "":
		return  # 重播的那条放完了
	var id := _saying
	_saying = ""
	_saying_voice = VoiceOut.NONE
	_mouth.finished(id)


## 断线、退到后台、退出：还没出的不出，正在放的那条停在一半，都不回（dropped 只回身体的 hush；身体到点照实记不确定）
func _stop_mouth() -> void:
	_mouth.clear()
	_voice.stop()  # 点过重播的那条不在嘴的队列里


## 点了一条语音：她没在说话时才重播
func _replay(voice_id: int) -> void:
	if _mouth.is_idle():
		_voice.play(voice_id)


## 她的语音开始放 / 放完了：从喇叭出来时麦克风先别收；插着耳机（有线的、蓝牙的）她的声音进不了麦克风，照常收（11-14 用户定）。
## 按开始放那一刻算：放到一半才插上耳机的，这一条放完才生效
func _on_voice_busy(on: bool) -> void:
	_her_loud = on and not _on_headphones()
	_mute()


## 麦克风那一路先别收：她的声音正从喇叭出来，或者他正按着输入框说话
func _mute() -> void:
	_mic.set_muted(_her_loud or _holding)


func _on_headphones() -> bool:
	return _audio != null and (bool(_audio.isWiredHeadsetOn()) or bool(_audio.isBluetoothA2dpOn()))


# ---- 每一帧 ----

func _process(_delta: float) -> void:
	var now := Time.get_ticks_msec()
	if _picker.wants_frames() and not _paused and now >= _grab_at and _camera.grab(_picker.frame):
		_grab_at = now + int(UiStyle.CAMERA_CHECK_SECONDS * 1000.0)
	if _knock_ms >= 0 and now - _knock_ms >= int(UiStyle.KNOCK_TIMEOUT_SECONDS * 1000.0):
		_knock_ms = -1
		_view.show_knock(UiStyle.EYE_TEXT_KNOCK_SLOW)
	if OS.get_name() != "Android":
		return
	var small := DisplayServer.is_in_pip_mode()
	if small != _small:  # 缩成小窗 / 回到整屏：界面换个样子
		_small = small
		_view.set_compact(small)
	var picture := _camera.texture()
	if picture != null and Vector2i(picture.get_size()) != _window_shape:  # 小窗的宽高跟着画面（转了 90°、手机横过来就变）
		_window_shape = Vector2i(picture.get_size())
		DisplayServer.pip_mode_set_aspect_ratio(_window_shape.x, _window_shape.y)


## 相机、连接、她那头、开关变了：报他给什么、开关麦克风、把现在的情形喂给界面
func _refresh() -> void:
	var running := _camera.state == CameraSense.State.RUNNING
	# 相机开成了才算给了画面；还在开的时候（换前后摄也经过这一步）先照旧报，开成了、开不成再说
	if _camera.state != CameraSense.State.STARTING:
		_image = Protocol.GIVE_CAMERA if _camera_on and running and not _paused else ""
	# "开着麦克风"要麦克风真有数据进来（MicSense.alive）；开不开麦克风仍按他的开关
	_link.send_give(_image, _sound_on and _mic.alive, _voice_on)
	# 画面从哪来：哪个摄像头。换了，她之前看到的、框的都对不上，画面那一路从头来
	var source := "front" if settings.camera_front else "back"
	_picker.set_gives(_image, _sound_on, source)
	_mic.set_listening(_picker.wants_sound() and not _paused)
	_view.show_state(_status(running), _camera.why, _camera_on, _sound_on, _voice_on,
		_camera.texture() if running else null, settings.camera_front)
	var away := UiStyle.EYE_TEXT_AWAY
	if _doing() != "":
		away += " · " + _doing()
	_view.show_her(_here, _see, _hear, away)  # 她那头开着什么（和桌面头上的标记一样，不看他给没给）


func _status(running: bool) -> EyeView.Status:
	if _replaced:
		return EyeView.Status.REPLACED
	if not _link.is_up():
		return EyeView.Status.OFFLINE
	if not _camera_on:
		return EyeView.Status.OFF
	match _camera.state:
		CameraSense.State.STARTING:
			return EyeView.Status.STARTING
		CameraSense.State.FAILED:
			return EyeView.Status.FAILED
	return EyeView.Status.READY if running else EyeView.Status.OFF
