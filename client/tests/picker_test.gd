extends SceneTree
## 通话时挑（src/senses/picker.gd、scene_pack.gd）的检查：不连身体，问判断、写字由假的连接照剧本回。
## 后面几条查连接（src/net/body_link.gd）自己的规矩：问太久没回的自己放弃、重发的 say 不带图、拒收按 id 认、
## 开着隐私模式时路上来的她的话不出。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/picker_test.gd

var _failed := 0


class FakeLink extends BodyLink:
	var asked: Array = []  # [what, payload]
	var answers := {}  # what -> 回什么（Dictionary），没写的回 {"error": "没写"}
	var scenes: Array = []  # 发出去的 scene（解析过的）
	var says: Array = []  # [text, image, heard, more]
	var sent_parts: Array = []  # 每句 say 带的（Picker.say_parts）
	var starts: Array = []  # 每句 say 带的开口时刻（毫秒；-1 是没带）
	var answer_for := Callable()  # 填了就由它按 (what, payload) 定回什么，比 answers 优先
	var order: Array = []  # 发出去的 say 和 Picker 的 saying 按先后记：["saying"]、["say", text]
	var hold := false  # 为真时答案先压着（还在问），release 才回
	var held: Array = []  # 压着的：[done, answer]
	var limit := Protocol.ASK_BUSY_MAX  # 同时最多问几道（身体那边满了就设小）
	var saw := Callable()  # Picker 的 saw：挑出来送的一份她看到了就叫它
	var she_looks := true  # 为假时送去的一份先没人看（她在忙），要自己叫 Picker.saw

	func can_ask() -> bool:
		return held.size() < limit

	func asking() -> int:
		return held.size()

	func ask(what: String, payload: Dictionary, done: Callable) -> bool:
		if not can_ask():
			return false
		asked.append([what, payload])
		var answer: Dictionary = answer_for.call(what, payload) if answer_for.is_valid() else answers.get(what, {"error": "没写"})
		if hold:
			held.append([done, answer])
		else:
			done.call_deferred(answer)
		return true

	## 压着的第 i 道回来（不填是全部，按问的先后）
	func release(i := -1) -> void:
		var out: Array = held if i < 0 else [held[i]]
		if i < 0:
			held = []
		else:
			held.remove_at(i)
		for h in out:
			(h[0] as Callable).call(h[1])

	func count(what: String) -> int:
		return asked.filter(func(a): return a[0] == what).size()

	func send_scene_text(text: String) -> void:
		var scene = JSON.parse_string(text)
		scenes.append(scene)
		if she_looks and saw.is_valid() and scene is Dictionary and scene.has("why"):
			saw.call(scene["id"])  # 身体那边她当场就看到了这一份（回 saw）

	func send_say(text: String, parts := {}, heard := false, more := false, started := -1) -> String:
		says.append([text, parts.get("image", {}), heard, more])
		sent_parts.append(parts)
		starts.append(started)
		order.append(["say", text])
		return "c-%d" % says.size()


## 不连身体的连接：发出去的消息只记下（查 BodyLink 自己的规矩）
class FakeNet extends BodyLink:
	var sent: Array = []

	func _send(msg: Dictionary) -> void:
		sent.append(msg.duplicate(true))


func _init() -> void:
	_run.call_deferred()


func _run() -> void:
	_board_fits_the_aspect_and_pixels()
	await _first_scene_then_only_important_changes()
	await _unimportant_changes_become_notes_and_ride_with_the_next()
	await _his_voice_to_her_becomes_his_words()
	await _it_says_what_is_on_its_way()
	await _other_voices_ride_with_a_look()
	await _a_look_with_the_call_off_or_nothing_taken_says_why()
	await _nothing_goes_when_one_end_is_closed()
	await _a_late_answer_from_before_is_dropped()
	await _no_old_picture_after_a_refusal_or_a_switch()
	await _a_picture_taken_back_while_packing_does_not_go()
	await _the_picture_leaves_room_for_his_words()
	await _one_picture_is_written_at_a_time()
	await _computer_sound_is_only_noted()
	await _mic_off_midway_stops_the_rest()
	await _the_box_follows_the_picture_she_saw()
	await _an_unimportant_picture_is_not_asked_again()
	await _his_words_go_in_the_order_he_said_them()
	await _a_picture_she_already_saw_is_not_sent_again()
	await _his_sounds_survive_a_picture_taken_back_while_packing()
	await _a_busy_body_means_wait_and_ask_again()
	await _a_new_source_starts_the_picture_over()
	await _sounds_are_taken_when_a_scene_really_goes()
	await _the_picture_leaves_minutes_for_his_words()
	await _what_was_missed_rides_with_the_next_scene()
	await _one_scene_waits_for_her_and_the_rest_become_lines()
	await _late_saw_from_the_old_source_does_not_release_the_new_scene()
	await _her_focus_holds_back_until_the_least_gap()
	await _nothing_new_for_the_most_gap_sends_one_anyway()
	await _only_sound_goes_on_its_own_at_the_most_gap()
	await _toggling_one_path_keeps_the_pace()
	await _his_words_bring_along_what_piled_up()
	_a_lost_answer_is_given_up_on_its_own()
	_devices_do_not_share_say_ids()
	_the_link_resends_words_without_the_picture_and_drops_the_rejected_one()
	for node in root.get_children():  # 退出前收干净：工作线程做完、排着的回调走完，再释放
		node.queue_free()
	await _settle()
	print("picker_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _check(label: String, ok: bool) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)


func _settle() -> void:
	for i in 30:  # 工作线程编好、call_deferred 回到主线程
		await process_frame
		OS.delay_msec(5)


func _picker() -> Array:
	var link := FakeLink.new()
	root.add_child(link)
	var p := Picker.new()
	p.link = link
	link.saw = p.saw
	root.add_child(p)
	return [p, link]


func _img(color: Color, size := Vector2i(320, 180)) -> Image:
	var img := Image.create(size.x, size.y, false, Image.FORMAT_RGB8)
	img.fill(color)
	return img


func _board_fits_the_aspect_and_pixels() -> void:
	for n in [1, 2, 3, 5, 6]:
		var cells: Array = []
		for i in n:
			cells.append({"img": ScenePack.cell(_img(Color(0.1 * i, 0.5, 0.5), Vector2i(1920, 1080))), "label": "12:34:5%d" % i})
		var b := ScenePack.board(cells)
		var ratio := float(b.get_width()) / b.get_height()
		_check("%d 格的小图宽高比在方形到 16:9 之间（%.2f）" % [n, ratio],
			ratio >= Protocol.BOARD_ASPECT_MIN - 0.01 and ratio <= Protocol.BOARD_ASPECT_MAX + 0.01)
		_check("%d 格的小图不超像素上限" % n, b.get_width() * b.get_height() <= Protocol.BOARD_MAX_PIXELS)
	var portrait := ScenePack.board([{"img": ScenePack.cell(_img(Color.WHITE, Vector2i(1080, 1440))), "label": "01:02:03"}])
	_check("竖着拍的一格也垫进范围", float(portrait.get_width()) / portrait.get_height() >= Protocol.BOARD_ASPECT_MIN - 0.01)


func _first_scene_then_only_important_changes() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	_check("画面那一路通着", p.wants_frames() and not p.wants_sound())
	p.frame(_img(Color.RED))
	await _settle()
	_check("通话刚开的第一张直接送", link.scenes.size() == 1 and link.scenes[0].get("why") == Protocol.WHY_FIRST
		and link.scenes[0].has("main") and not link.asked.any(func(a): return a[0] == Protocol.ASK_IMPORTANT))
	p.frame(_img(Color.RED))
	await _settle()
	_check("没变化不问、不送", link.asked.is_empty() and link.scenes.size() == 1)
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("变化大就问重要吗", link.asked.size() == 1 and link.asked[0][0] == Protocol.ASK_IMPORTANT
		and link.asked[0][1].has("before") and link.asked[0][1].has("now"))
	_check("判成重要就送一份", link.scenes.size() == 2 and link.scenes[1].get("why") == Protocol.WHY_CHANGED)
	p.set_call(false, false, false)
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("通话关了不再送", link.scenes.size() == 2)


func _unimportant_changes_become_notes_and_ride_with_the_next() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": false}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "他切到了浏览器"}
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("不重要的写成一句、不送", link.scenes.size() == 1
		and link.asked.any(func(a): return a[0] == Protocol.ASK_WRITE_PICTURE))
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.YELLOW))
	await _settle()
	var last: Dictionary = link.scenes[-1]
	_check("下一份带上攒着的字", last.get("notes", []).size() == 1 and last["notes"][0]["text"] == "他切到了浏览器")
	_check("下一份带上之前变化大的那张拼的小图", last.has("board"))


## 一次只让一份等着她看：身体回 saw 之前，判成重要的也不送、不写字，只留在小图里；她看到了补一份当下的，中间那几张跟着小图走
func _one_scene_waits_for_her_and_the_rest_become_lines() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	link.she_looks = false  # 她在忙：送去的一份先没人看
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "他打开了视频"}
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("上一份她还没看到：重要的也不送、不写字", link.scenes.size() == 1 and link.count(Protocol.ASK_WRITE_PICTURE) == 0)
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("还没看到：接着攒在小图里", link.scenes.size() == 1 and link.count(Protocol.ASK_WRITE_PICTURE) == 0)
	p.saw(link.scenes[-1]["id"])
	await _settle()
	var last: Dictionary = link.scenes[-1]
	_check("她看到了：补一份当下的", link.scenes.size() == 2 and last.get("why") == Protocol.WHY_CHANGED and last.has("main"))
	_check("中间那一张跟着小图走，不带字", last.has("board") and last.get("notes", []).is_empty())
	p.frame(_img(Color.YELLOW))
	await _settle()
	_check("补的那一份她也还没看到：照样等", link.scenes.size() == 2)
	p.saw(link.scenes[-1]["id"])
	await _settle()
	_check("看到了再补", link.scenes.size() == 3)
	p.saw(link.scenes[-1]["id"])
	await _settle()
	_check("没有欠着的不补", link.scenes.size() == 3)
	p.frame(_img(Color.WHITE))
	await _settle()
	_check("没有在等她看的：重要的照旧当场送", link.scenes.size() == 4)


## 假的钟：节奏按它算（毫秒）。返回 [picker, link, 钟]，钟是 {"t": 毫秒}，往前拨就改 t
func _paced(min_gap: int, max_gap: int, image := Protocol.GIVE_SCREEN, sound := false) -> Array:
	var pl := _picker()
	var p: Picker = pl[0]
	var clock := {"t": 1000000}
	p.clock = func() -> int: return clock["t"]
	p.set_gives(image, sound)
	p.set_call(true, image != "", sound, min_gap, max_gap)
	return [p, pl[1], clock]


func _late_saw_from_the_old_source_does_not_release_the_new_scene() -> void:
	const MIN_GAP := 5
	var pl := _paced(MIN_GAP, 3600)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	link.she_looks = false
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.RED))
	await _settle()
	var old_id: String = link.scenes[-1]["id"]
	p.set_gives(Protocol.GIVE_SCREEN, false, "另一块屏幕")
	p.frame(_img(Color.BLUE))
	await _settle()
	var new_id: String = link.scenes[-1]["id"]
	_check("换来源的第一张直接送，编号不同", link.scenes.size() == 2 and new_id != old_id)
	p.saw(old_id)
	clock["t"] += MIN_GAP * 1000
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("旧来源的回执迟到，过了最短间隔也不补送", link.scenes.size() == 2 and p._owed)
	p.saw(new_id)
	await _settle()
	_check("新来源的回执对上才补送", link.scenes.size() == 3)


## 专注度的下限：离上一份没到 min_gap，判成重要的也先不送、不写字（只进小图）；到了就补一份当下的
func _her_focus_holds_back_until_the_least_gap() -> void:
	var pl := _paced(45, 300)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "不该写"}
	clock["t"] += 10000
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("没到下限：重要的也不送、不写字", link.scenes.size() == 1 and link.count(Protocol.ASK_WRITE_PICTURE) == 0)
	clock["t"] += 10000
	p.frame(_img(Color.GREEN))
	await _settle()
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("已经排着一张重要的：再变也不问", link.count(Protocol.ASK_IMPORTANT) == 1)
	_check("排着时停在同一个画面上：小图只留一格", p._cells.size() == 2)
	clock["t"] += 30000  # 离第一张过了 50 秒
	await _settle()
	var last: Dictionary = link.scenes[-1]
	_check("过了下限：补一份当下的（%d 份）" % link.scenes.size(), link.scenes.size() == 2
		and last.get("why") == Protocol.WHY_CHANGED and last.has("board"))
	p.set_call(true, true, false, 15, 120)  # 她换成"盯着"：马上照新的算
	clock["t"] += 16000
	p.frame(_img(Color.YELLOW))
	await _settle()
	_check("换了档：照新的下限送", link.scenes.size() == 3)
	_check("送出去以后再变，照样问", link.count(Protocol.ASK_IMPORTANT) == 2)


## 专注度的上限：一直没送过、到了 max_gap，画面没变也送一份当下的
func _nothing_new_for_the_most_gap_sends_one_anyway() -> void:
	var pl := _paced(45, 300)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	p.frame(_img(Color.RED))
	await _settle()
	clock["t"] += 299000
	p.frame(_img(Color.RED))
	await _settle()
	_check("没到上限：不送", link.scenes.size() == 1)
	clock["t"] += 2000
	p.frame(_img(Color.RED))
	await _settle()
	_check("到了上限：送一份当下的", link.scenes.size() == 2 and link.scenes[-1].get("why") == Protocol.WHY_DUE
		and link.scenes[-1].has("main"))
	await _settle()
	_check("送完从头数，不接着送", link.scenes.size() == 2)


## 只有声音一路通着：攒着的声音到了 max_gap 单送一份（不带图）；没攒着就不送
func _only_sound_goes_on_its_own_at_the_most_gap() -> void:
	var pl := _paced(45, 300, "", true)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	clock["t"] += 301000
	await _settle()
	_check("什么都没攒着：不送", link.scenes.is_empty())
	p._sounds.append({"at": clock["t"], "text": "", "sound": "钢琴曲", "from": Protocol.SOUND_FROM_COMPUTER})
	await _settle()
	_check("攒着声音、过了上限：单送一份", link.scenes.size() == 1 and link.scenes[0].get("why") == Protocol.WHY_DUE
		and not link.scenes[0].has("main") and link.scenes[0].get("sound", []).size() == 1)
	p.look("previous", true)  # 正在拼一份不带图的，挂断后又接通
	p.set_call(false, false, false)
	p.set_call(true, false, true)
	p._sounds.append({"at": clock["t"], "text": "新通话"})
	await _settle()
	_check("上一通没拼完的那份不能带走新通话的声音", link.scenes.size() == 1 and p._sounds.size() == 1)
	# 画面那一路也通着、源头一直没拍成（不截的程序在前台）：声音照样到点单送
	var pl2 := _paced(45, 300, Protocol.GIVE_SCREEN, true)
	var q: Picker = pl2[0]
	var qlink: FakeLink = pl2[1]
	var qclock: Dictionary = pl2[2]
	q.refused(Protocol.REFUSED_BLOCKED)
	q._sounds.append({"at": qclock["t"], "text": "", "sound": "钢琴曲", "from": Protocol.SOUND_FROM_COMPUTER})
	qclock["t"] += 301000
	await _settle()
	_check("没拍成也照样到点送声音", qlink.scenes.size() == 1 and qlink.scenes[0].get("why") == Protocol.WHY_DUE
		and not qlink.scenes[0].has("main"))


## 开关别的那一路不动节奏：画面在等下限时他关了麦克风，到点照旧补
func _toggling_one_path_keeps_the_pace() -> void:
	var pl := _paced(45, 300, Protocol.GIVE_SCREEN, true)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	clock["t"] += 40000
	p.frame(_img(Color.BLUE))
	await _settle()
	p.set_gives(Protocol.GIVE_SCREEN, false)  # 关了麦克风
	clock["t"] += 6000
	await _settle()
	_check("关麦克风不推迟画面：第 46 秒补上（%d 份）" % link.scenes.size(), link.scenes.size() == 2)


## 他说话时：当下的画面、之前几张拼的小图、攒着的字和声音一起带上；带了就算给到她了，下限从这时重新数
func _his_words_bring_along_what_piled_up() -> void:
	var pl := _paced(45, 300, Protocol.GIVE_SCREEN, true)
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var clock: Dictionary = pl[2]
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": false}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "他切到了浏览器"}
	clock["t"] += 50000
	p.frame(_img(Color.BLUE))
	await _settle()
	clock["t"] += 1000
	p.frame(_img(Color.BLUE))  # 当下这张没再变：变了的那张跟着小图、字走
	p._sounds.append({"at": clock["t"], "text": "", "sound": "钢琴曲", "from": Protocol.SOUND_FROM_COMPUTER})
	var parts := p.say_parts()
	_check("带上画面、小图、攒着的字和声音：%s" % [parts.keys()], parts.has("image") and parts.has("board")
		and parts.get("notes", []).size() == 1 and parts.get("sound", []).size() == 1)
	_check("带走了就清掉", p.say_parts().keys() == ["image"])
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	clock["t"] += 10000
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("他刚说完话：下限从那时重新数，重要的也先不送", link.scenes.size() == 1)


func _his_voice_to_her_becomes_his_words() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var heard: Array = []
	p.heard_him.connect(func(id: String, text: String) -> void: heard.append([id, text]))
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "你在干嘛", "sound": "一个人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": true}
	var two_seconds := PackedByteArray()
	two_seconds.resize(2 * 2 * Protocol.SOUND_RATE)
	var cut_at := Time.get_ticks_msec()
	p.sound(two_seconds)
	await _settle()
	_check("他开口的时刻是这段录起的那一刻（切下来的时刻往前推两秒）：%s" % [link.starts],
		link.starts.size() == 1 and absi(int(link.starts[0]) - (cut_at - 2000)) <= 50)
	_check("先写成字、再问对她说的吗", link.asked.size() == 2 and link.asked[0][0] == Protocol.ASK_WRITE_SOUND
		and link.asked[1][0] == Protocol.ASK_TO_HER and link.asked[1][1]["text"] == "你在干嘛")
	_check("对她说的当他的话送出去（heard，没开画面就不带图）", link.says.size() == 1
		and link.says[0][0] == "你在干嘛" and link.says[0][2] == true and link.says[0][1].is_empty())
	_check("静下来才切的一段：不带 more", link.says[0][3] == false)
	_check("界面知道这一句", heard.size() == 1 and heard[0][1] == "你在干嘛")
	p.sound(PackedByteArray([1, 2, 3, 4]), true, true)
	await _settle()
	_check("说满上限切开的一段：送去时带 more", link.says.size() == 2 and link.says[1][3] == true)


## 他那头的输入状态（界面拿去画，11-22）：几段话在路上、有一段没成、送出一张、有一张排着
func _it_says_what_is_on_its_way() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var pending: Array = []
	var lost := [0]
	var sent := [0]
	var waiting: Array = []
	p.sound_pending.connect(func(n: int) -> void: pending.append(n))
	p.sound_lost.connect(func() -> void: lost[0] += 1)
	p.picture_sent.connect(func() -> void: sent[0] += 1)
	p.picture_waiting.connect(func(on: bool) -> void: waiting.append(on))
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "你在干嘛", "sound": "一个人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": true}
	pending.clear()
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	_check("一段话切下来就算在路上，有了着落就不算：%s" % [pending], pending.size() >= 2 and pending[0] == 1 and pending[-1] == 0)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"error": "没写成"}
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	_check("没写成字的那段：说一声没成，也不再算在路上", lost[0] == 1 and pending[-1] == 0)
	link.she_looks = false
	p.frame(_img(Color.RED))
	await _settle()
	_check("送出一张说一声", sent[0] == 1 and waiting.is_empty())
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "换了画面"}
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("上一张她还没看：这一张排着：%s" % [waiting], sent[0] == 1 and waiting == [true])
	p.saw(link.scenes[-1]["id"])
	await _settle()
	_check("她看到了：排着的补送出去，不再排着：%s" % [waiting], sent[0] == 2 and waiting == [true, false])
	var before := pending.size()
	p.sound(PackedByteArray([1, 2, 3, 4]), false)
	await _settle()
	_check("电脑里放出来的那段不算他说的：不挂在等、没成也不闪：%s" % [pending.slice(before)],
		pending.slice(before).all(func(n: int) -> bool: return n == 0) and lost[0] == 1)
	p.sound(PackedByteArray([1, 2, 3, 4]))
	_check("他说的一段切下来就挂上", pending[-1] == 1)
	p.set_call(false, false, false)
	_check("关了通话：在路上的清掉", pending[-1] == 0)


func _other_voices_ride_with_a_look() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "今天天气不错", "sound": "电视里的人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": false}
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	_check("不是对她说的不送", link.says.is_empty())
	p.look("l-1", true)
	await _settle()
	var got: Dictionary = link.scenes[-1]
	_check("身体要一份时带上这段时间的声音", got.get("req") == "l-1" and got.get("sound", []).size() == 1
		and got["sound"][0]["text"] == "今天天气不错" and not got.has("main"))
	_check("麦克风录的标 room", got["sound"][0].get("from") == Protocol.SOUND_FROM_ROOM)
	_check("交给身体写字时也说是麦克风录的", link.asked[0][1].get("from") == Protocol.SOUND_FROM_ROOM)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "", "sound": "钢琴曲"}
	p.sound(PackedByteArray([1, 2, 3, 4]), false)
	await _settle()
	var written: Array = link.asked.filter(func(a: Array) -> bool: return a[0] == Protocol.ASK_WRITE_SOUND)
	_check("电脑里放出来的交给身体写字时说是 computer", written[-1][1].get("from") == Protocol.SOUND_FROM_COMPUTER)
	p.look("l-3", true)
	await _settle()
	var played: Array = link.scenes[-1].get("sound", [])
	_check("电脑里放出来的标 computer：%s" % [played], played.size() == 1
		and played[0].get("from") == Protocol.SOUND_FROM_COMPUTER and played[0]["sound"] == "钢琴曲")


func _a_look_with_the_call_off_or_nothing_taken_says_why() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.look("l-2", true)
	await _settle()
	_check("通话没开回没拍成", link.scenes[-1].get("refused") == Protocol.REFUSED_FAILED)
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.refused(Protocol.REFUSED_BLOCKED)
	p.look("l-3", false)
	await _settle()
	_check("一张都没拍成回原因", link.scenes[-1].get("req") == "l-3" and link.scenes[-1].get("refused") == Protocol.REFUSED_BLOCKED)


func _nothing_goes_when_one_end_is_closed() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives("", false)  # 他没给画面、没开麦克风
	p.set_call(true, true, true, 0, 3600)
	_check("他那头关着，两路都不通", not p.wants_frames() and not p.wants_sound())
	p.frame(_img(Color.RED))
	p.sound(PackedByteArray([1, 2]))
	await _settle()
	_check("什么都不问、不送", link.asked.is_empty() and link.scenes.is_empty())
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.frame(_img(Color.RED))
	await _settle()
	_check("他给了画面，下一张直接送", link.scenes.size() == 1 and link.scenes[0].get("why") == Protocol.WHY_FIRST)
	_check("说话时带上当下的画面", p.say_parts().has("image"))


func _a_late_answer_from_before_is_dropped() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	link.hold = true
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.BLUE))
	await _settle()
	p.set_call(false, false, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	p.frame(_img(Color.BLUE))
	await _settle()
	_check("新的一次通话照常问（%d 道压着）" % link.held.size(), link.held.size() == 2 and link.scenes.size() == 2)
	link.release(0)  # 上一次通话问的那道回来了
	await _settle()
	_check("上一次通话问的回来了不要：不送，这次在问的也还在问", link.scenes.size() == 2 and not p._judged.is_empty())
	link.release()
	await _settle()
	_check("这次问的照常送", link.scenes.size() == 3 and link.scenes[2].get("why") == Protocol.WHY_CHANGED)


func _no_old_picture_after_a_refusal_or_a_switch() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	_check("拍到了：说话带画面", p.say_parts().has("image"))
	p.refused(Protocol.REFUSED_BLOCKED)
	_check("没拍成以后说话不带之前那张", not p.say_parts().has("image"))
	p.look("l-4", true)
	await _settle()
	_check("身体要一份：照实回没拍成", link.scenes[-1].get("req") == "l-4"
		and link.scenes[-1].get("refused") == Protocol.REFUSED_BLOCKED and not link.scenes[-1].has("main"))
	p.frame(_img(Color.RED))
	await _settle()
	p.set_gives(Protocol.GIVE_CAMERA, false)  # 换了画面
	_check("换了画面：之前那张不带", not p.say_parts().has("image"))
	p.look("l-5", true)
	await _settle()
	_check("换了画面、还没拍到：回没拍成", link.scenes[-1].get("req") == "l-5"
		and link.scenes[-1].get("refused") == Protocol.REFUSED_FAILED)
	p.frame(_img(Color.RED))
	await _settle()
	_check("换了画面的第一张直接送", link.scenes[-1].get("why") == Protocol.WHY_FIRST)


func _a_picture_taken_back_while_packing_does_not_go() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	p.set_gives("", false)  # 还在拼的时候他收回了画面
	await _settle()
	_check("拼的时候收回了画面，这一份不送", link.scenes.is_empty())


func _the_picture_leaves_room_for_his_words() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	var pcm := PackedByteArray([1, 2, 3, 4])
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	p.frame(_img(Color.BLACK))
	await _settle()
	link.hold = true
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "你看这个", "sound": "一个人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": true}
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.sound(pcm)
	p.sound(pcm)
	p.frame(_img(Color.WHITE))
	await _settle()
	_check("已经有 %d 道在问：画面那一路不问" % UiStyle.PICK_PICTURE_ASKS, link.count(Protocol.ASK_IMPORTANT) == 0)
	link.limit = 2  # 身体那边满了
	p.sound(pcm)
	await _settle()
	_check("问不了的一段排着等", link.count(Protocol.ASK_WRITE_SOUND) == 2 and p._waiting.size() == 1)
	link.limit = Protocol.ASK_BUSY_MAX
	await _settle()
	_check("有了名额就问", link.count(Protocol.ASK_WRITE_SOUND) == 3 and p._waiting.is_empty())
	link.release()
	await _settle()
	_check("写成的字接着问对她说的吗", link.count(Protocol.ASK_TO_HER) == 3)
	link.release()
	await _settle()
	_check("对她说的都当他的话送出去", link.says.size() == 3)
	link.limit = 0
	p.sound(pcm)
	p._waiting[0]["since"] -= int(UiStyle.PICK_SOUND_WAIT_SECONDS * 1000.0) + 1000
	await _settle()
	_check("排太久的不问了", p._waiting.is_empty() and link.count(Protocol.ASK_WRITE_SOUND) == 3)


func _one_picture_is_written_at_a_time() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.BLACK))
	await _settle()
	link.hold = true
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": false}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "他切了窗口"}
	p.frame(_img(Color.WHITE))
	await _settle()
	p.frame(_img(Color.BLACK))
	await _settle()
	_check("在问重要吗时，再来的变化不再问", link.count(Protocol.ASK_IMPORTANT) == 1)
	link.release()  # 不重要：写一句（压着）
	await _settle()
	p.frame(_img(Color.BLACK))  # 判过的是白的：和它比，黑的是变了
	await _settle()
	_check("写着一句时照样问下一张重要吗", link.count(Protocol.ASK_IMPORTANT) == 2
		and link.count(Protocol.ASK_WRITE_PICTURE) == 1)
	link.release(1)  # 下一张也不重要
	await _settle()
	_check("一次只写一张", link.count(Protocol.ASK_WRITE_PICTURE) == 1)
	_check("写字的那头正忙、轮不上的那张不算没写成：%s" % [p._missed], p._missed["unwritten"] == 0)


func _computer_sound_is_only_noted() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "欢迎收看", "sound": "电视里的人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": true}
	p.sound(PackedByteArray([1, 2, 3, 4]), false)
	await _settle()
	_check("电脑里放出来的只写成字，不问对她说的吗", link.count(Protocol.ASK_WRITE_SOUND) == 1
		and link.count(Protocol.ASK_TO_HER) == 0 and link.says.is_empty())
	p.look("l-6", true)
	await _settle()
	_check("跟下一份走", link.scenes[-1].get("sound", []).size() == 1 and link.scenes[-1]["sound"][0]["text"] == "欢迎收看")


func _mic_off_midway_stops_the_rest() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	link.hold = true
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "你好", "sound": "一个人"}
	link.answers[Protocol.ASK_TO_HER] = {"yes": true}
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	p.set_gives("", false)  # 他关了麦克风
	link.release()
	await _settle()
	_check("关了麦克风：还在问的回来了不接着问、不送", link.count(Protocol.ASK_TO_HER) == 0 and link.says.is_empty())
	p.set_gives("", true)
	link.hold = false
	p.look("l-7", true)
	await _settle()
	_check("关之前的声音也不跟下一份走", link.scenes[-1].get("sound", []).is_empty())


func _the_box_follows_the_picture_she_saw() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED), {"rect": Rect2i(0, 0, 100, 100)})
	await _settle()
	p.frame(_img(Color.RED), {"rect": Rect2i(100, 0, 100, 100)})  # 没变化，不送
	await _settle()
	_check("框一块按她看到的那张：%s" % [p.shown_meta()], p.shown_meta().get("rect") == Rect2i(0, 0, 100, 100))
	p.set_call(false, false, false)
	_check("通话关了就没有她看到的那张", p.shown_meta().is_empty())


## 判成不重要以后，停在这个画面上不再问（和问过的那张比，不和她看到的那张比）；换了才再问，before 还是她看到的那张
func _an_unimportant_picture_is_not_asked_again() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": false}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "他切到了浏览器"}
	p.frame(_img(Color.BLUE))
	await _settle()
	for i in 3:
		p.frame(_img(Color.BLUE))
		await _settle()
	_check("停在不重要的画面上不再问（问了 %d 次）" % link.count(Protocol.ASK_IMPORTANT),
		link.count(Protocol.ASK_IMPORTANT) == 1 and link.count(Protocol.ASK_WRITE_PICTURE) == 1)
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("换了画面才再问", link.count(Protocol.ASK_IMPORTANT) == 2)
	_check("她看到的还是第一张（问的 before、框一块都按它）", p._shown.img.get_pixel(0, 0).r > 0.9 and link.scenes.size() == 1)


## 他连着说的几段：写字、判断一起问，谁先回来都行；送出去按他说的先后，每句送之前先碰一下"我在"
func _his_words_go_in_the_order_he_said_them() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.saying.connect(func() -> void: link.order.append(["saying"]))
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	link.hold = true
	link.answer_for = func(what: String, payload: Dictionary) -> Dictionary:
		if what == Protocol.ASK_WRITE_SOUND:
			return {"text": "第%d句" % Marshalls.base64_to_raw(payload["pcm"])[0], "sound": "一个人"}
		return {"yes": true}
	p.sound(PackedByteArray([1, 1]))
	p.sound(PackedByteArray([2, 2]))
	await _settle()
	link.release(1)  # 后说的那句先写完
	await _settle()
	link.release(1)  # 它的"对她说的吗"也先回来
	await _settle()
	_check("前面那句还没着落：后说的先等着", link.says.is_empty() and link.count(Protocol.ASK_TO_HER) == 1)
	link.release(0)  # 先说的那句写完了
	await _settle()
	link.release()  # 它也是对她说的
	await _settle()
	_check("按他说的先后送：%s" % [link.says], link.says.size() == 2 and link.says[0][0] == "第1句" and link.says[1][0] == "第2句")
	_check("每句送之前先碰一下\"我在\"：%s" % [link.order],
		link.order == [["saying"], ["say", "第1句"], ["saying"], ["say", "第2句"]])
	link.hold = false
	link.answer_for = func(what: String, _payload: Dictionary) -> Dictionary:
		return {"error": "没成"} if what == Protocol.ASK_WRITE_SOUND else {"yes": true}
	p.sound(PackedByteArray([3, 3]))
	await _settle()
	link.answer_for = func(what: String, payload: Dictionary) -> Dictionary:
		if what == Protocol.ASK_WRITE_SOUND:
			return {"text": "第%d句" % Marshalls.base64_to_raw(payload["pcm"])[0], "sound": "一个人"}
		return {"yes": true}
	p.sound(PackedByteArray([4, 4]))
	await _settle()
	_check("没写成的那段也算有了着落，后面的不卡住：%s" % [link.says], link.says.size() == 3 and link.says[2][0] == "第4句")


## 在问"重要吗"时身体要了一份（心跳）：她已经看到了这张，答案回来不再送一遍
func _a_picture_she_already_saw_is_not_sent_again() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false)
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	link.hold = true
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.BLUE))
	await _settle()
	p.look("l-8", true)  # 主图就是这张蓝的
	await _settle()
	var n := link.scenes.size()
	link.release()
	await _settle()
	_check("问的时候她已经看到了这张：不再送（%d → %d 份）" % [n, link.scenes.size()], n == 2 and link.scenes.size() == n)
	link.hold = false
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.GREEN))
	await _settle()
	_check("之后照常和送过的那张比", link.scenes.size() == n + 1 and link.scenes[-1].get("why") == Protocol.WHY_CHANGED)


## 拼着一份时画面那一路从头来了：图不送，声音那一路的字照样有着落
func _his_sounds_survive_a_picture_taken_back_while_packing() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	p._sounds.append({"at": Time.get_ticks_msec(), "text": "电视里在放新闻", "sound": "电视"})
	p.frame(_img(Color.RED))  # 第一张：正拼着
	p.set_gives("", true)  # 他收回了画面，麦克风还开着
	await _settle()
	_check("收回了画面：拼着的那份不送", link.scenes.is_empty())
	p.look("l-9", true)
	await _settle()
	_check("声音的字跟下一份走", link.scenes[-1].get("req") == "l-9" and link.scenes[-1].get("sound", []).size() == 1)
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.frame(_img(Color.RED))
	await _settle()
	p._sounds.append({"at": Time.get_ticks_msec(), "text": "又一句", "sound": "一个人"})
	p.look("l-10", true)  # 正拼着
	p.set_gives("", true)
	await _settle()
	var got: Dictionary = link.scenes[-1]
	_check("身体要的那份拼着时画面那一路关了：回不带图、带着声音的字：%s" % [got.keys()], got.get("req") == "l-10"
		and not got.has("main") and not got.has("refused") and got.get("sound", []).size() == 1)
	p.set_gives(Protocol.GIVE_SCREEN, true, "a")
	p.frame(_img(Color.RED))
	await _settle()
	p._sounds.append({"at": Time.get_ticks_msec(), "text": "第三句", "sound": "一个人"})
	p.look("l-11", true)  # 正拼着
	p.set_gives(Protocol.GIVE_SCREEN, true, "b")  # 画面换了来源，还开着
	await _settle()
	got = link.scenes[-1]
	_check("换了来源：身体要的那份照实回没拍成，声音的字照样带上", got.get("req") == "l-11"
		and got.get("refused") == Protocol.REFUSED_FAILED and got.get("sound", []).size() == 1 and p._sounds.is_empty())


## 这段时间的声音在一份真发出去那一刻才取：拼的时候声音那一路从头来了，旧的不跟着走；最多留 SCENE_LINES_MAX 条；
## 画面一直没拍成时，心跳那一份照样带上声音
func _sounds_are_taken_when_a_scene_really_goes() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	p.frame(_img(Color.RED))
	await _settle()
	p._sounds.append({"at": Time.get_ticks_msec(), "text": "关麦克风之前的一句", "sound": "一个人"})
	p.look("l-20", true)  # 正拼着
	p.set_gives(Protocol.GIVE_SCREEN, false)  # 他关了麦克风：声音那一路从头来
	await _settle()
	var got: Dictionary = link.scenes[-1]
	_check("拼的时候关了麦克风：发出去的那份不带关之前的声音：%s" % [got.get("sound")], got.get("req") == "l-20"
		and got.has("main") and got.get("sound", [1]).is_empty())
	p.set_gives(Protocol.GIVE_SCREEN, true)
	for i in Protocol.SCENE_LINES_MAX + 5:
		p._resolve({"seq": i}, {"sound": {"at": Time.get_ticks_msec(), "text": "第 %d 句" % i, "sound": ""}})
	_check("攒着的声音最多 %d 条：%d" % [Protocol.SCENE_LINES_MAX, p._sounds.size()], p._sounds.size() == Protocol.SCENE_LINES_MAX
		and p._sounds[-1]["text"] == "第 %d 句" % (Protocol.SCENE_LINES_MAX + 4))
	var long_sounds := Picker.new()
	for i in 10:
		long_sounds._resolve({"seq": i}, {"sound": {"at": Time.get_ticks_msec(), "text": "长".repeat(200), "sound": ""}})
	_check("声音的字一共最多 %d 个字：留了 %d 条" % [UiStyle.PICK_NOTES_MAX_CHARS, long_sounds._sounds.size()],
		long_sounds._sounds.size() == UiStyle.PICK_NOTES_MAX_CHARS / 200 and long_sounds._missed["dropped"] == 10 - long_sounds._sounds.size())
	long_sounds.free()
	p.refused(Protocol.REFUSED_BLOCKED)
	p.look("l-21", false)
	await _settle()
	got = link.scenes[-1]
	_check("一直没拍成：心跳那份回原因，声音照样带上", got.get("refused") == Protocol.REFUSED_BLOCKED
		and got.get("sound", []).size() == Protocol.SCENE_LINES_MAX and p._sounds.is_empty())


## 画面那一路一分钟最多问 PICK_PICTURE_PER_MINUTE 次：剩下的留给他的话
func _the_picture_leaves_minutes_for_his_words() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	link.answers[Protocol.ASK_WRITE_SOUND] = {"text": "", "sound": "键盘声"}
	p.frame(_img(Color.BLACK))
	await _settle()
	var now := Time.get_ticks_msec()
	for i in UiStyle.PICK_PICTURE_PER_MINUTE:
		p._pic_asks.append(now)
	p.frame(_img(Color.WHITE))
	await _settle()
	_check("这一分钟画面那一路问够了：不再问", link.count(Protocol.ASK_IMPORTANT) == 0)
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	_check("他的声音照样问", link.count(Protocol.ASK_WRITE_SOUND) == 1)
	p._pic_asks[0] = now - 61000  # 一分钟前的那次不算了
	p._pic_asks.sort()
	p.frame(_img(Color.WHITE))  # 和最近问过的那张（黑的）比照样变了
	await _settle()
	_check("一分钟过了又能问", link.count(Protocol.ASK_IMPORTANT) == 1)


## 漏了的照实数着，随下一份报（missed），报了清零：那边没给看几次、没写成几段、排太久丢了几段
func _what_was_missed_rides_with_the_next_scene() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, true)
	p.set_call(true, true, true, 0, 3600)
	p.frame(_img(Color.BLACK))
	await _settle()
	_check("头一份没有漏了的", not link.scenes[-1].has("missed"))
	p.refused(Protocol.REFUSED_BLOCKED)
	p.refused(Protocol.REFUSED_BLOCKED)
	link.answers[Protocol.ASK_WRITE_SOUND] = {"error": "坏了"}
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	link.limit = 0
	p.sound(PackedByteArray([1, 2, 3, 4]))
	p._waiting[0]["since"] -= int(UiStyle.PICK_SOUND_WAIT_SECONDS * 1000.0) + 1000
	await _settle()
	link.limit = Protocol.ASK_BUSY_MAX
	p.look("l-30", false)
	await _settle()
	var got: Dictionary = link.scenes[-1]
	_check("没拍成的那份带着漏了的：%s" % [got.get("missed")], got.get("refused") == Protocol.REFUSED_BLOCKED
		and got.get("missed") == {"refused": 2.0, "unwritten": 1.0, "dropped": 1.0})  # JSON 读回来是浮点
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	p.frame(_img(Color.WHITE))
	await _settle()
	_check("报过的清零，下一份不再带", link.scenes[-1].has("main") and not link.scenes[-1].has("missed"))
	link.answers[Protocol.ASK_IMPORTANT] = {"yes": false}
	link.answers[Protocol.ASK_WRITE_PICTURE] = {"text": ""}
	p.frame(_img(Color.BLACK))
	await _settle()
	p.look("l-31", true)
	await _settle()
	got = link.scenes[-1]
	_check("判成不重要、没写成一句：算没写成：%s" % [got.get("missed")], got.get("missed") == {"unwritten": 1.0})
	for i in Protocol.SCENE_LINES_MAX + 1:
		p._on_written_picture(p._pic_gen, i, {"text": str(i)})
	var parts := p.say_parts()
	_check("攒着的字超过条数也算漏了一条", parts["notes"][0]["text"] == "1" and p._missed["dropped"] == 1)


## 身体说忙（busy）：声音那一段放回去，隔一会儿再问；画面那一道就算了（不写字），下一张照样和原来那张比
func _a_busy_body_means_wait_and_ask_again() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives("", true)
	p.set_call(true, false, true, 0, 3600)
	var tries := [0]
	link.answer_for = func(what: String, _payload: Dictionary) -> Dictionary:
		if what == Protocol.ASK_WRITE_SOUND:
			tries[0] += 1
			return {"error": "太快了", "busy": true} if tries[0] == 1 else {"text": "等等我", "sound": "一个人"}
		return {"yes": true}
	p.sound(PackedByteArray([1, 2, 3, 4]))
	await _settle()
	_check("说忙以后先不再问", link.count(Protocol.ASK_WRITE_SOUND) == 1 and p._waiting.size() == 1)
	p._calm_at = 0  # 测试里不真等那一秒
	await _settle()
	_check("隔一会儿再问，问成了照常送", link.count(Protocol.ASK_WRITE_SOUND) == 2 and link.says.size() == 1)
	var ql := _picker()
	var q: Picker = ql[0]
	var qlink: FakeLink = ql[1]
	q.set_gives(Protocol.GIVE_SCREEN, false)
	q.set_call(true, true, false, 0, 3600)
	q.frame(_img(Color.RED))
	await _settle()
	qlink.answers[Protocol.ASK_IMPORTANT] = {"error": "太快了", "busy": true}
	qlink.answers[Protocol.ASK_WRITE_PICTURE] = {"text": "不该写"}
	q.frame(_img(Color.BLUE))
	await _settle()
	_check("画面那一道说忙：不写字、不送", qlink.count(Protocol.ASK_WRITE_PICTURE) == 0 and qlink.scenes.size() == 1)
	qlink.answers[Protocol.ASK_IMPORTANT] = {"yes": true}
	q.frame(_img(Color.BLUE))
	await _settle()
	_check("下一张照样和原来那张比、再问", qlink.count(Protocol.ASK_IMPORTANT) == 2 and qlink.scenes.size() == 2)


## 画面换了来源（桌面改了不截名单、手机换了摄像头）：画面那一路从头来，之前截的都不算数
func _a_new_source_starts_the_picture_over() -> void:
	var pl := _picker()
	var p: Picker = pl[0]
	var link: FakeLink = pl[1]
	p.set_gives(Protocol.GIVE_SCREEN, false, "Weixin.exe")
	p.set_call(true, true, false, 0, 3600)
	p.frame(_img(Color.RED), {"rect": Rect2i(0, 0, 100, 100)})
	await _settle()
	_check("拍到了：说话带画面", p.say_parts().has("image") and not p.shown_meta().is_empty())
	p.set_gives(Protocol.GIVE_SCREEN, false, "Weixin.exe\nQQ.exe")  # 改了不截名单
	_check("改了名单：之前截的不带，她看到的那张也不算", not p.say_parts().has("image") and p.shown_meta().is_empty())
	p.frame(_img(Color.RED))
	await _settle()
	_check("换了来源的第一张直接送", link.scenes.size() == 2 and link.scenes[-1].get("why") == Protocol.WHY_FIRST)
	p.set_gives(Protocol.GIVE_SCREEN, false, "Weixin.exe\nQQ.exe")  # 一样的再报一次
	_check("来源没变不从头来", p.say_parts().has("image"))


## 问了太久没回的，连接按自己的钟放弃、各回一次；回调里再查名额（can_ask）不出错
func _a_lost_answer_is_given_up_on_its_own() -> void:
	var link := BodyLink.new()
	root.add_child(link)
	var got: Array = []
	var old := Time.get_ticks_msec() - BodyLink.ASK_GIVE_UP_MS - 1000
	var first := func(answer: Dictionary) -> void:
		got.append(answer.get("error", ""))
		link.can_ask()  # 回调里再查一次名额：不碰这一批
	var second := func(answer: Dictionary) -> void:
		got.append(answer.get("error", ""))
	link._asks["a-1"] = {"done": first, "at": old}
	link._asks["a-2"] = {"done": second, "at": old}
	link._asks["a-3"] = {"done": second, "at": Time.get_ticks_msec()}  # 还没到点
	link._process(0.0)
	_check("问太久没回的自己放弃、各回一次：%s" % [got], got.size() == 2 and got.all(func(e): return e != "")
		and link._asks.keys() == ["a-3"])
	link.queue_free()


## 身体按编号跨设备去重，两台同时发的话也得各有编号
func _devices_do_not_share_say_ids() -> void:
	var desk := FakeNet.new()
	var phone := FakeNet.new()
	phone.set_phone()
	_check("手机和桌面同时发的第一句各有编号", desk.send_say("你好") != phone.send_say("我在"))
	desk.free()
	phone.free()


## 重发的 say 不带图（中间他可能关了画面、改了名单）；拒收按 id 删那一句；敲门被拒报出来；开着隐私模式时路上来的她的话不出
func _the_link_resends_words_without_the_picture_and_drops_the_rejected_one() -> void:
	var net := FakeNet.new()
	net.configure("wss://old.invalid/", "a", "桌面")
	net._open = true
	var dropped: Array = []
	net.say_dropped.connect(func(id: String) -> void: dropped.append(id))
	var a := net.send_say("你看这个", {"image": {"format": "jpeg", "image": "AAAA"}, "notes": [{"ago": 3, "text": "x"}]})
	var b := net.send_say("还有这个", {}, true, false, Time.get_ticks_msec() - 5000)
	_check("头一次连着画面发", net.sent.size() == 2 and net.sent[0].has("image") and not net.sent[1].has("image"))
	_check("开口的时刻带成几秒前，打的字不带：%s" % [net.sent], not net.sent[0].has("ago") and int(net.sent[1]["ago"]) == 5)
	net.sent.clear()
	net._after_hello()
	var resent := net.sent.filter(func(m): return m["type"] == Protocol.T_SAY)
	_check("连回来重发的只有字：%s" % [resent], resent.size() == 2 and resent[0]["id"] == a and not resent[0].has("image")
		and resent[0]["text"] == "你看这个")
	_check("重发时照开口的时刻现算几秒前", int(resent[1]["ago"]) >= 5)
	net._handle(JSON.stringify({"type": "rejected", "about": "say", "reason": "text 不能空", "id": b}))
	_check("拒收的按 id 删那一句", dropped == [b] and net._pending_says.has(a) and not net._pending_says.has(b))
	net._handle(JSON.stringify({"type": "rejected", "about": "say", "reason": "id 要是 1～40 个字符"}))
	_check("没带 id 的只记下、不删", dropped == [b] and net._pending_says.has(a))
	net._backoff = 8.0  # 被拒、断开过几次，退避已经涨上去了
	net._on_open()
	_check("连上那一下退避不清零（hello 被拒时照样越等越久）", net._backoff == 8.0)
	net._handle(JSON.stringify({"type": "here", "on": false}))
	_check("身体收下 hello、回了 here 才从头等", net._backoff == Protocol.RECONNECT_MIN_SECONDS)
	var knocks: Array = []
	net.knock_rejected.connect(func(reason: String) -> void: knocks.append(reason))
	net._handle(JSON.stringify({"type": "rejected", "about": "knock", "reason": "没亮信号，不收 knock"}))
	_check("敲门被拒报出来", knocks.size() == 1)
	var heard: Array = []
	net.bubble_received.connect(func(id: String, _t: String, _e: String, _m: String, _v: Dictionary, _mu: bool) -> void: heard.append(id))
	net._privacy = true
	net._handle(JSON.stringify({"type": "bubble", "id": "9", "text": "在吗"}))
	_check("开着隐私模式：路上来的她的话不出", heard.is_empty())
	net._privacy = false
	net._handle(JSON.stringify({"type": "bubble", "id": "10", "text": "在吗"}))
	_check("关了照常出", heard == ["10"])
	net.sent.clear()
	net.configure("wss://new.invalid/", "b", "桌面")
	net._after_hello()
	_check("改地址后未确认的私聊标成未送达，不发往新地址", dropped == [b, a] and
		not net.sent.any(func(m): return m["type"] == Protocol.T_SAY))
	net.free()
