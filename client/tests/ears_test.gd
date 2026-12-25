extends SceneTree
## 耳朵（src/senses/ears.gd）这一头的检查：不起耳朵的子进程、不录电脑里的声音，直接喂假的小块看切出来的段；
## 一代一代的子进程拿几个只睡觉的 PowerShell 顶替（不碰声音），看旧进程迟到的回调碰不到新的、停的时候收得干净。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/ears_test.gd

const LOUD := 0.1
const QUIET := 0.0

var _failed := 0


func _init() -> void:
	_a_sentence_then_quiet_is_one_segment()
	_quiet_blocks_end_a_segment_like_silence()
	_a_segment_next_to_a_blocked_app_is_dropped()
	_lines_from_the_helper_are_fed_only_while_listening()
	_an_old_process_cannot_touch_the_new_one()
	_a_process_that_quits_by_itself_is_cleaned_up()
	_mic_blocks_go_to_the_mic_source()
	_pcm_round_trip()
	print("ears_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _check(label: String, ok: bool) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)


func _ears() -> Array:
	var e := Ears.new()
	root.add_child(e)
	var got: Array = []
	e.cut.connect(func(pcm: PackedByteArray) -> void: got.append(pcm))
	return [e, got]


## 一段正弦：seconds 秒、幅度 amp，按 0.1 秒一小块喂，时刻从 t0 往后走；交回喂完的时刻
func _play(e: Ears, seconds: float, amp: float, t0: int) -> int:
	var block := int(Protocol.SOUND_RATE * 0.1)
	var t := t0
	for b in int(seconds / 0.1):
		var s := PackedFloat32Array()
		s.resize(block)
		for i in block:
			s[i] = amp * sin(TAU * 220.0 * (b * block + i) / Protocol.SOUND_RATE)
		t += 100
		e.feed(s, t)
	return t


func _a_sentence_then_quiet_is_one_segment() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var got: Array = eg[1]
	var t := _play(e, 1.0, QUIET, 0)
	t = _play(e, 2.0, LOUD, t)
	_play(e, UiStyle.MIC_SILENCE_SECONDS + 0.5, QUIET, t)
	var seconds: float = got[0].size() / float(Protocol.SOUND_RATE * 2) if got.size() == 1 else -1.0
	_check("说了 2 秒、静下来：切出一段，前后各留一点（%.2f 秒）" % seconds,
		absf(seconds - (2.0 + UiStyle.MIC_PAD_SECONDS * 2.0)) < 0.06)


func _quiet_blocks_end_a_segment_like_silence() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var got: Array = eg[1]
	e.set_listening(true)
	var t := _play(e, 2.0, LOUD, 0)
	for i in int(UiStyle.MIC_SILENCE_SECONDS / 0.1) + 2:  # 子进程报的 quiet：设备没给数据也算静
		e._on_line(e._gen, JSON.stringify({"quiet": int(Protocol.SOUND_RATE * 0.1)}))
	_check("没声音的小块也让这一段说完", got.size() == 1)


func _a_segment_next_to_a_blocked_app_is_dropped() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var got: Array = eg[1]
	var now := Time.get_ticks_msec()
	e.taint()  # 名单里的程序这会儿在出声
	var t := _play(e, 2.0, LOUD, now)
	_play(e, UiStyle.MIC_SILENCE_SECONDS + 0.5, QUIET, t)
	_check("挨着名单程序出声的那一段不要", got.is_empty())
	var later := now + 60 * 1000
	t = _play(e, 2.0, LOUD, later)
	_play(e, UiStyle.MIC_SILENCE_SECONDS + 0.5, QUIET, t)
	_check("隔得远的照常切出来", got.size() == 1)


func _lines_from_the_helper_are_fed_only_while_listening() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var got: Array = eg[1]
	var loud := PackedByteArray()
	loud.resize(int(Protocol.SOUND_RATE * 0.1) * 2)
	for i in loud.size() / 2:
		loud.encode_s16(i * 2, int(LOUD * 32767 * sin(TAU * 220.0 * i / Protocol.SOUND_RATE)))
	var line := JSON.stringify({"pcm": Marshalls.raw_to_base64(loud)})
	for i in 20:
		e._on_line(e._gen, line)
	for i in int(UiStyle.MIC_SILENCE_SECONDS / 0.1) + 2:
		e._on_line(e._gen, JSON.stringify({"quiet": int(Protocol.SOUND_RATE * 0.1)}))
	_check("不听的时候交回来的不切", got.is_empty())
	e.set_listening(true)
	for i in 20:
		e._on_line(e._gen, line)
	for i in int(UiStyle.MIC_SILENCE_SECONDS / 0.1) + 2:
		e._on_line(e._gen, JSON.stringify({"quiet": int(Protocol.SOUND_RATE * 0.1)}))
	_check("听着的时候切出一段", got.size() == 1)


## 一小块有声的（0.1 秒），子进程交回来的那种一行
func _loud_line() -> String:
	var loud := PackedByteArray()
	loud.resize(int(Protocol.SOUND_RATE * 0.1) * 2)
	for i in loud.size() / 2:
		loud.encode_s16(i * 2, int(LOUD * 32767 * sin(TAU * 220.0 * i / Protocol.SOUND_RATE)))
	return JSON.stringify({"pcm": Marshalls.raw_to_base64(loud)})


## 说一句、再静下来够切出一段的那么多行，都当 gen 那一代交回来的
func _say_from(e: Ears, gen: int) -> void:
	var line := _loud_line()
	for i in 20:
		e._on_line(gen, line)
	for i in int(UiStyle.MIC_SILENCE_SECONDS / 0.1) + 2:
		e._on_line(gen, JSON.stringify({"quiet": int(Protocol.SOUND_RATE * 0.1)}))


## 顶替耳朵子进程的：一个只睡觉的 PowerShell（不碰声音），交回进程号
func _sleeper() -> int:
	return OS.create_process("powershell", ["-NoProfile", "-Command", "Start-Sleep -Seconds 30"])


## 一个已经做完的线程，顶替读子进程的那个
func _done_thread() -> Thread:
	var t := Thread.new()
	t.start(func() -> void: pass)
	return t


## 进程 pid 停没停（OS.kill 之后要一小会儿）
func _gone(pid: int) -> bool:
	var deadline := Time.get_ticks_msec() + 3000
	while OS.is_process_running(pid) and Time.get_ticks_msec() < deadline:
		OS.delay_msec(20)
	return not OS.is_process_running(pid)


## 她改看、听时通话在同一帧里关了又开：停了旧进程（上一代）、起了新的（这一代），旧进程迟到的小块、"开好了"、
## "退出了"都不认，新进程照常；停的时候杀掉、收掉读它的线程，之后它迟到的也不认
func _an_old_process_cannot_touch_the_new_one() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var got: Array = eg[1]
	e.set_listening(true)
	var old := e._gen
	var pid := _sleeper()
	_check("起得了顶替的进程", pid > 0)
	if pid <= 0:
		return
	e._gen += 1  # 照 start() 那样换一代，只是不真起耳朵
	e._pid = pid
	e._thread = _done_thread()
	_say_from(e, old)
	_check("旧进程交回来的小块不切", got.is_empty())
	e._on_line(old, JSON.stringify({"ready": true}))
	_check("旧进程的\"开好了\"不当成新进程开好了", not e._ready_to_hear)
	e._on_gone(old)
	_check("旧进程迟到的\"退出了\"不清掉新进程", e.running() and e._pid == pid and OS.is_process_running(pid))
	_say_from(e, e._gen)
	_check("新进程交回来的照常切", got.size() == 1)
	var before_stop := e._gen
	e.stop()
	_check("停的时候杀掉进程、收掉读它的线程", _gone(pid) and not e.running() and e._thread == null)
	_say_from(e, before_stop)
	e._on_gone(before_stop)
	_check("停掉以后它迟到的都不认", got.size() == 1 and not e.running())
	e.stop()  # 没在跑时再停也没事
	_check("没在跑时再停也没事", not e.running())


## 子进程自己退出了（读它的线程读到头）：认现在这一代的，进程收掉、线程收掉，之后能再起
func _a_process_that_quits_by_itself_is_cleaned_up() -> void:
	var eg := _ears()
	var e: Ears = eg[0]
	var pid := _sleeper()
	_check("起得了顶替的进程", pid > 0)
	if pid <= 0:
		return
	e._gen += 1
	e._pid = pid
	e._thread = _done_thread()
	e._on_gone(e._gen)
	_check("自己退出了：收掉，算没在跑", _gone(pid) and not e.running() and e._thread == null)


## 麦克风那一路：开着才经 mic 交出去、不进电脑那一路的切段；开着的 MicEars 取得到，关了以后耳朵不再开麦克风
func _mic_blocks_go_to_the_mic_source() -> void:
	var x := _ears()
	var e: Ears = x[0]
	var got: Array = x[1]
	var block := PackedByteArray()
	block.resize(int(Protocol.SOUND_RATE * 0.1) * 2)
	block.encode_s16(0, 16384)
	var line := JSON.stringify({"mic": Marshalls.raw_to_base64(block)})
	var source := MicEars.new(e)
	root.add_child(source)
	e._on_line(e._gen, line)
	_check("麦克风没开：交回来的不要", source.take().is_empty())
	source.open()
	_check("开了来源：耳朵那边麦克风开着", e._mic)
	e.set_listening(true)  # 电脑那一路也开着：麦克风的小块不进它的切段
	for i in 3:
		e._on_line(e._gen, line)
	var samples := source.take()
	_check("开着时取得到（%d 个采样）" % samples.size(),
		samples.size() == int(Protocol.SOUND_RATE * 0.1) * 3 and absf(samples[0] - 0.5) < 0.001)
	_check("取过就空了", source.take().is_empty())
	for i in 20 + int(UiStyle.MIC_SILENCE_SECONDS / 0.1):
		e._on_line(e._gen, line)
	_check("麦克风的小块不进电脑那一路的切段", got.is_empty())
	source.close()
	_check("关了来源：耳朵那边麦克风关了", not e._mic)
	e._on_line(e._gen, line)
	_check("关了以后交回来的不要", source.take().is_empty())
	source.queue_free()
	e.queue_free()


func _pcm_round_trip() -> void:
	var pcm := PackedByteArray()
	pcm.resize(4)
	pcm.encode_s16(0, 16384)
	pcm.encode_s16(2, -32768)
	var s := Ears.samples_of(pcm)
	_check("16 位转回采样", s.size() == 2 and absf(s[0] - 0.5) < 0.001 and s[1] == -1.0)
