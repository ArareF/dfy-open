extends SceneTree
## 她的话怎么放（共用的嘴 src/app/mouth.gd，和桌面、手机两个出口）的检查：不连身体、不出声（放完由测试直接叫），
## 喂假的语音。只有字的显示出来就算放完；带语音的放完才算，期间 busy（麦克风不收）；按收到的先后放；他插话时没开始的
## 丢掉、正在放的放完照样算；他关了"她的声音"时只出字（正放着的那条当场停、算放完；身体只发了字、标着 muted 的
## 也标小喇叭）；断线清掉的不回（手机退到后台、退出也是：dropped 只回身体的 hush）；
## 解不开的语音当只有字的，字也没有的不回。两个出口各测接线。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/mouth_test.gd

var _failed := 0


## 假的出口：只记嘴叫它做了什么
class FakeOutlet:
	var shown: Array = []  # [id, muted]
	var started: Array = []  # [id, 秒数]
	var stops := 0

	func show_text(part: Dictionary, muted: bool) -> void:
		shown.append([part["id"], muted])

	func start_voice(part: Dictionary, stream: AudioStream) -> void:
		started.append([part["id"], stream.get_length()])

	func stop_voice() -> void:
		stops += 1


## 用占位形象，只记她说了哪几段、嘴动多久
class FakeAvatar extends Avatar:
	var talks: Array = []  # [text, seconds]

	func on_bubble(text: String, _expression: String, _motion: String, seconds := -1.0) -> void:
		talks.append([text, seconds])


class Ear:
	var spoken: Array = []
	var dropped: Array = []
	var busy: Array = []


## 记录提示音真实响了几次（照旧走 BubblePop 的冷却逻辑）
class SpyPop extends BubblePop:
	var count := 0

	func play() -> bool:
		var fired := super.play()
		if fired:
			count += 1
		return fired


func _init() -> void:
	_run.call_deferred()


func _run() -> void:
	_text_is_said_when_shown()
	_voice_is_said_when_played_in_order()
	_hush_drops_the_waiting_ones()
	_nothing_new_comes_out_while_he_is_speaking()
	_voice_off_shows_text_only()
	_clear_says_nothing()
	_bad_voice_is_text_and_nothing_is_dropped()
	_desk_outlet_bubbles_and_mouth_length()
	await _desk_outlet_survives_cleared_bubbles()
	_phone_outlet_lists_and_plays()
	_phone_paused_during_hold()
	_bubble_pop_sound_and_cooldown()
	_bubble_pop_only_for_silent_bubbles()
	await create_timer(UiStyle.VOICE_TAIL_SECONDS).timeout  # 给混音线程时间放掉最后一批播放实例
	print("mouth_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _check(label: String, ok: bool) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)


func _mouth(outlet: Object) -> Array:
	var m := Mouth.new()
	m.outlet = outlet
	root.add_child(m)
	var ear := Ear.new()
	m.spoken.connect(func(id: String): ear.spoken.append(id))
	m.dropped.connect(func(ids: Array): ear.dropped.append(ids))
	m.busy_changed.connect(func(on: bool): ear.busy.append(on))
	return [m, ear, outlet]


## 一段 seconds 秒的静音 WAV（16 位单声道 16kHz），交接文档 bubble 的 voice 那样包好
static func _voice(seconds: float) -> Dictionary:
	var rate := 16000
	var pcm := PackedByteArray()
	pcm.resize(int(rate * seconds) * 2)
	var wav := PackedByteArray()
	wav.append_array("RIFF".to_ascii_buffer())
	wav.append_array(_u32(36 + pcm.size()))
	wav.append_array("WAVEfmt ".to_ascii_buffer())
	wav.append_array(_u32(16))
	wav.append_array(_u16(1))  # PCM
	wav.append_array(_u16(1))  # 单声道
	wav.append_array(_u32(rate))
	wav.append_array(_u32(rate * 2))
	wav.append_array(_u16(2))
	wav.append_array(_u16(16))
	wav.append_array("data".to_ascii_buffer())
	wav.append_array(_u32(pcm.size()))
	wav.append_array(pcm)
	return {"format": Protocol.VOICE_FORMAT, "data": Marshalls.raw_to_base64(wav)}


static func _u32(n: int) -> PackedByteArray:
	var b := PackedByteArray()
	b.resize(4)
	b.encode_u32(0, n)
	return b


static func _u16(n: int) -> PackedByteArray:
	var b := PackedByteArray()
	b.resize(2)
	b.encode_u16(0, n)
	return b


# ---- 共用的规矩（假的出口） ----

func _text_is_said_when_shown() -> void:
	var p := _mouth(FakeOutlet.new())
	p[0].add("b-1", "你好", "", "", {})
	_check("只有字的显示出来就算：%s" % [p[1].spoken], p[1].spoken == ["b-1"] and p[2].shown == [["b-1", false]])
	_check("只有字的不算在出声", not p[0].is_busy() and p[1].busy.is_empty() and p[0].is_idle())
	p[0].queue_free()


func _voice_is_said_when_played_in_order() -> void:
	var p := _mouth(FakeOutlet.new())
	var m: Mouth = p[0]
	m.add("b-1", "第一段", "", "", _voice(0.5))
	m.add("b-2", "第二段", "", "", {})
	_check("带语音的放完才算，后面的等着：%s" % [p[1].spoken], p[1].spoken.is_empty() and p[2].shown.is_empty())
	_check("出口按语音的真实长度放：%s" % [p[2].started], p[2].started.size() == 1 and absf(p[2].started[0][1] - 0.5) < 0.05)
	_check("出声期间 busy（麦克风不收）", m.is_busy() and p[1].busy == [true] and not m.is_idle())
	m.finished("b-9")
	_check("不是正在放的那条放完了不理", p[1].spoken.is_empty())
	m.finished("b-1")
	_check("放完回 spoken，接着出下一段：%s" % [p[1].spoken], p[1].spoken == ["b-1", "b-2"])
	_check("放完还留一小段尾巴才不 busy", m.is_busy())
	m._quiet_at_ms = 0
	m._process(0.0)
	_check("尾巴过了不 busy：%s" % [p[1].busy], not m.is_busy() and p[1].busy == [true, false])
	m.queue_free()


func _hush_drops_the_waiting_ones() -> void:
	var p := _mouth(FakeOutlet.new())
	var m: Mouth = p[0]
	m.add("b-1", "正在说", "", "", _voice(0.5))
	m.add("b-2", "还没说", "", "", {})
	m.add("b-3", "也没说", "", "", _voice(0.5))
	m.hush()
	_check("没开始的按先后回 dropped：%s" % [p[1].dropped], p[1].dropped == [["b-2", "b-3"]])
	_check("没开始的不显示", p[2].shown.is_empty() and p[2].started.size() == 1)
	m.finished("b-1")
	_check("正在放的放完照样回 spoken：%s" % [p[1].spoken], p[1].spoken == ["b-1"])
	m.hush()
	_check("一条都没有就不回", p[1].dropped.size() == 1)
	m.queue_free()


func _nothing_new_comes_out_while_he_is_speaking() -> void:
	var p := _mouth(FakeOutlet.new())
	var m: Mouth = p[0]
	m.add("b-1", "正在说", "", "", _voice(0.5))
	m.waiting = true  # 他按住说话了
	m.add("b-2", "只有字", "", "", {})
	m.finished("b-1")
	_check("他正在说：放完的照样回 spoken，排着的先不出：%s" % [p[1].spoken], p[1].spoken == ["b-1"] and p[2].shown.is_empty())
	m.waiting = false
	_check("他说完了：从排着的第一条接着出：%s" % [p[1].spoken], p[1].spoken == ["b-1", "b-2"] and p[2].shown == [["b-2", false]])
	m.waiting = true
	m.add("b-3", "新来的", "", "", _voice(0.5))
	_check("他正在说时新来的不开始放", p[2].started.size() == 1 and not m.is_idle())
	m.hush()
	_check("这时插话照样丢掉排着的：%s" % [p[1].dropped], p[1].dropped == [["b-3"]])
	m.waiting = false
	_check("丢掉了的不再出", p[2].started.size() == 1 and m.is_idle())
	m.queue_free()


func _voice_off_shows_text_only() -> void:
	var p := _mouth(FakeOutlet.new())
	var m: Mouth = p[0]
	m.play_voice = false
	m.add("b-1", "出声说的", "", "", _voice(0.5))
	_check("关了她的声音：只出字（标划掉的喇叭），显示出来就算", p[1].spoken == ["b-1"]
		and p[2].shown == [["b-1", true]] and not m.is_busy())
	m.play_voice = true
	m.add("b-2", "正说着", "", "", _voice(0.5))
	m.add("b-3", "下一段", "", "", _voice(0.5))
	m.play_voice = false
	_check("正放着时关了：出口停下，这条当场算放完，后面的只出字：%s" % [p[1].spoken],
		p[2].stops == 1 and p[1].spoken == ["b-1", "b-2", "b-3"] and p[2].shown[-1] == ["b-3", true])
	m.play_voice = true
	m.add("b-4", "身体只发了字", "", "", {}, true)
	m.add("b-5", "本来就是打的字", "", "", {})
	_check("身体知道他关了、只发了字（muted）：也标小喇叭；打的字不标：%s" % [p[2].shown],
		p[2].shown.slice(-2) == [["b-4", true], ["b-5", false]] and p[1].spoken.slice(-2) == ["b-4", "b-5"])
	m.queue_free()


func _clear_says_nothing() -> void:
	var p := _mouth(FakeOutlet.new())
	var m: Mouth = p[0]
	m.add("b-1", "正在说", "", "", _voice(0.5))
	m.add("b-2", "还没说", "", "", {})
	m.clear()
	m.finished("b-1")
	_check("断线清掉的：出口停下，不回 spoken、也不回 dropped", p[2].stops == 1 and p[1].spoken.is_empty()
		and p[1].dropped.is_empty() and m.is_idle())
	m.queue_free()


func _bad_voice_is_text_and_nothing_is_dropped() -> void:
	var p := _mouth(FakeOutlet.new())
	p[0].add("b-1", "格式不认", "", "", {"format": "mp3", "data": "AAAA"})
	p[0].add("b-2", "解不开", "", "", {"format": Protocol.VOICE_FORMAT, "data": "不是 base64"})
	_check("解不开的语音当只有字的：%s" % [p[1].spoken], p[1].spoken == ["b-1", "b-2"]
		and p[2].shown == [["b-1", false], ["b-2", false]])
	p[0].add("b-3", "", "", "", {"format": "mp3", "data": "AAAA"})
	_check("字也没有、声也放不了的出不了，不回 spoken、也不回 dropped（dropped 只答 hush）：%s %s" % [p[1].spoken, p[1].dropped],
		p[1].spoken == ["b-1", "b-2"] and p[1].dropped.is_empty())
	p[0].queue_free()


# ---- 两个出口的接线 ----

func _fake_avatar() -> FakeAvatar:
	var avatar := FakeAvatar.new()
	root.add_child(avatar)
	# setup 才会挂上所有子节点，释放时才能一起收走。
	avatar.setup(CharacterPack.load_pack("placeholder"), UiStyle.AVATAR_HEIGHT)
	return avatar


func _desk_outlet_bubbles_and_mouth_length() -> void:
	var bubbles := BubbleStack.new()
	var avatar := _fake_avatar()
	var outlet := DeskOutlet.new()
	outlet.bubbles = bubbles
	outlet.avatar = avatar
	root.add_child(bubbles)
	root.add_child(outlet)
	var p := _mouth(outlet)
	outlet.mouth = p[0]
	p[0].add("b-1", "第一段", "", "", _voice(0.5))
	p[0].add("b-2", "第二段", "", "", {})
	_check("桌面：念了的出成气泡、嘴按语音的真实长度动：%s" % [avatar.talks],
		bubbles._bubbles.size() == 1 and avatar.talks.size() == 1 and absf(avatar.talks[0][1] - 0.5) < 0.05)
	outlet._on_finished()  # 声音放到头（测试里不出声，直接叫）
	_check("桌面：放完告诉嘴，回 spoken、出下一段（嘴按字数动）：%s" % [p[1].spoken],
		p[1].spoken == ["b-1", "b-2"] and bubbles._bubbles.size() == 2 and avatar.talks[1][1] < 0.0)
	p[0].queue_free()
	outlet.queue_free()
	bubbles.queue_free()
	avatar.free()


## 正放着的那条气泡被整列清掉（开隐私模式）以后再停：不碰已经放掉的气泡
func _desk_outlet_survives_cleared_bubbles() -> void:
	var bubbles := BubbleStack.new()
	var avatar := _fake_avatar()
	var outlet := DeskOutlet.new()
	outlet.bubbles = bubbles
	outlet.avatar = avatar
	root.add_child(bubbles)
	root.add_child(outlet)
	var p := _mouth(outlet)
	outlet.mouth = p[0]
	p[0].add("b-1", "正说着", "", "", _voice(0.5))
	bubbles.clear()
	await process_frame  # 气泡真放掉了
	p[0].clear()  # 出口停下正放的那条
	_check("桌面：气泡没了再停不出错", outlet._row == null and p[0].is_idle())
	p[0].queue_free()
	outlet.queue_free()
	bubbles.queue_free()
	avatar.free()


func _phone_outlet_lists_and_plays() -> void:
	var view := EyeView.new()
	root.add_child(view)
	var voice := VoiceOut.new()
	root.add_child(voice)
	var eye: Control = load("res://src/eye/eye.gd").new()  # 不进场景树：不读设置、不开相机，只当出口用
	eye._view = view
	eye._voice = voice
	voice.done.connect(eye._on_voice_done)
	var p := _mouth(eye)
	eye._mouth = p[0]
	p[0].add("b-1", "いいなぁ", "", "", _voice(0.5))
	p[0].add("b-2", "食べたい", "", "", {})
	_check("手机：念了的排进消息、交给 VoiceOut 放", view.messages.count() == 1 and voice.playing() != VoiceOut.NONE)
	voice._on_finished()  # 放到头（测试里不出声，直接叫）
	_check("手机：放完告诉嘴，回 spoken、出下一段：%s" % [p[1].spoken],
		p[1].spoken == ["b-1", "b-2"] and view.messages.count() == 2)
	p[0].add("b-3", "またね", "", "", _voice(0.5))
	p[0].add("b-3b", "まだ言ってない", "", "", {})
	eye._stop_mouth()
	_check("手机：退到后台，正在放的停下、排着的不出，都不回（dropped 只回身体的 hush）：%s" % [p[1].dropped],
		voice.playing() == VoiceOut.NONE and p[1].spoken.size() == 2 and p[1].dropped.is_empty() and p[0].is_idle())
	p[0].add("b-4", "聞こえてないかな", "", "", {}, true)
	_check("手机：只出了字的那句标小喇叭", view.messages.count() == 4 and view.messages._rows[-1].muted
		and view.messages._rows[-1].icon != null)
	p[0].queue_free()
	voice.queue_free()
	view.queue_free()
	eye.free()


func _phone_paused_during_hold() -> void:
	var eye := Eye.new()
	eye.settings = Settings.new()  # 没有地址，不连身体
	root.add_child(eye)
	var said := []
	eye._mouth.spoken.connect(func(id: String): said.append(id))
	eye._replay(eye._voice.keep(BubblePop.sound()))
	eye._on_hold()
	eye._link.bubble_received.emit("a", "还在排队", "", "", {}, false)
	eye.notification(Node.NOTIFICATION_APPLICATION_PAUSED)
	eye._link.bubble_received.emit("b", "退到后台才到", "", "", {}, false)
	_check("按住说话时退到后台：停掉重播，排着和迟到的话都不显示、不回 spoken",
		eye._voice.playing() == VoiceOut.NONE and eye._view.messages.count() == 0 and said.is_empty())
	eye.notification(Node.NOTIFICATION_APPLICATION_RESUMED)
	eye._link.bubble_received.emit("c", "回来了", "", "", {}, false)
	_check("回到前台后只出新来的话", said == ["c"])
	eye.shutdown()
	eye.queue_free()


func _bubble_pop_sound_and_cooldown() -> void:
	var stream := BubblePop.sound()
	_check("气泡提示音合成有效 WAV：%.3fs" % stream.get_length(),
		stream != null and stream.format == AudioStreamWAV.FORMAT_16_BITS
		and not stream.stereo and absf(stream.get_length() - BubblePop.SECONDS) < 0.005
		and stream.data.size() > 0)
	var now := [0]
	var pop := BubblePop.new()
	pop.clock = func() -> int: return now[0]
	root.add_child(pop)
	_check("首次弹出即使在 t=0 也照常响", pop.play())
	now[0] = UiStyle.BUBBLE_POP_COOLDOWN_MS - 1
	_check("冷却期内连发不重复响", not pop.play())
	now[0] = UiStyle.BUBBLE_POP_COOLDOWN_MS
	_check("过了冷却期再次弹出照常响", pop.play())
	pop.queue_free()


func _bubble_pop_only_for_silent_bubbles() -> void:
	# 桌面端：带语音（含中文被硬念）不响；纯文字、关人声后的静音文字照样响
	var now := [1000]
	var desk_pop := SpyPop.new()
	desk_pop.clock = func() -> int: return now[0]
	var bubbles := BubbleStack.new()
	var avatar := _fake_avatar()
	var outlet := DeskOutlet.new()
	outlet.bubbles = bubbles
	outlet.avatar = avatar
	outlet._pop.free()
	outlet._pop = desk_pop
	root.add_child(bubbles)
	root.add_child(outlet)
	var pd := _mouth(outlet)
	outlet.mouth = pd[0]
	pd[0].add("d-1", "中文の硬念", "", "", _voice(0.5))
	_check("桌面：中文被硬念出声时不响气泡提示音", desk_pop.count == 0)
	outlet._on_finished()
	pd[0].add("d-2", "纯中文无声", "", "", {})
	_check("桌面：纯文字气泡响一次提示音", desk_pop.count == 1)
	now[0] += UiStyle.BUBBLE_POP_COOLDOWN_MS
	pd[0].play_voice = false
	pd[0].add("d-3", "关了人声的句子", "", "", _voice(0.5))
	_check("桌面：关掉放她的声音开关时，提示音照样响", desk_pop.count == 2)
	pd[0].queue_free()
	outlet.queue_free()
	bubbles.queue_free()
	avatar.free()

	# 手机端：同样只在无语音出字时响
	now[0] = 1000
	var phone_pop := SpyPop.new()
	phone_pop.clock = func() -> int: return now[0]
	root.add_child(phone_pop)
	var view := EyeView.new()
	root.add_child(view)
	var voice := VoiceOut.new()
	root.add_child(voice)
	var eye: Control = load("res://src/eye/eye.gd").new()
	eye._view = view
	eye._voice = voice
	eye._pop = phone_pop
	voice.done.connect(eye._on_voice_done)
	var pp := _mouth(eye)
	eye._mouth = pp[0]
	pp[0].add("p-1", "中文の硬念", "", "", _voice(0.5))
	_check("手机：带语音播放时不响气泡提示音", phone_pop.count == 0)
	voice._on_finished()
	pp[0].add("p-2", "纯中文无声", "", "", {})
	_check("手机：纯文字气泡响一次提示音", phone_pop.count == 1)
	now[0] += UiStyle.BUBBLE_POP_COOLDOWN_MS
	pp[0].play_voice = false
	pp[0].add("p-3", "关了人声的句子", "", "", {}, true)
	_check("手机：关掉放她的声音开关时，提示音照样响", phone_pop.count == 2)
	pp[0].queue_free()
	phone_pop.queue_free()
	voice.queue_free()
	view.queue_free()
	eye.free()
