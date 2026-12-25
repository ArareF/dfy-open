extends SceneTree
## 麦克风活没活着的检查（src/senses/mic_sense.gd 的 watch，喂假的"这一帧进来几个采样"）：
## 开着听、MIC_DEAD_SECONDS 一直没有数据进来就当它死了（11-20 桌面上没插麦克风时碰到的），有数据进来就活了；
## 没开着听时不判；关掉以后留着上次知道的（不然 app 报一次"他开了麦克风"把她叫醒）；没给录音权限也算死的。
## 报给身体的"开着麦克风"照这个（app 那边接 alive_changed）。
## 最后看桌面的来源（耳朵交来的那一路，不起子进程）：来源关了再开、换一个新的都接得上。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/mic_test.gd

var _failed := 0


func _init() -> void:
	var mic := MicSense.new()
	var changes: Array = []
	mic.alive_changed.connect(func(alive: bool) -> void: changes.append(alive))
	var dead_ms := int(UiStyle.MIC_DEAD_SECONDS * 1000.0)
	mic.watch(0, 100000)
	_check("没开着听时不判", mic.alive and changes.is_empty())
	mic._heard_ms = 1000  # 刚开（_open 记下的时刻）
	mic.watch(0, 1000 + dead_ms - 1)
	_check("刚开、还没到 %s 秒：照样当活着" % UiStyle.MIC_DEAD_SECONDS, mic.alive and changes.is_empty())
	mic.watch(0, 1000 + dead_ms + 1)
	_check("开着听、一直没有数据进来：死了", not mic.alive and changes == [false])
	mic.watch(0, 1000 + dead_ms + 500)
	_check("死着的不再报第二次", changes == [false])
	mic.watch(480, 1000 + dead_ms + 600)
	_check("有数据进来就活了", mic.alive and changes == [false, true])
	mic.watch(0, 1000 + dead_ms + 700)
	_check("刚有过数据：不算死", mic.alive and changes == [false, true])
	mic.watch(0, 1000 + dead_ms * 2 + 601)
	_check("又一直没有：又死了", not mic.alive and changes == [false, true, false])
	mic._close()
	_check("关掉以后留着上次知道的：不报\"开了\"", not mic.alive and changes == [false, true, false])
	mic.watch(480, 1000 + dead_ms * 3)
	_check("下次开着听、有数据进来才变回活着", mic.alive and changes == [false, true, false, true])
	mic._waiting_permission = true
	mic._on_permission(MicSense.PERMISSION, false)
	_check("没给录音权限：算死的", not mic.alive and changes == [false, true, false, true, false])
	# 这一段正在录（界面上的红点）：开了一段就亮，切下来、不要了、先别收、关掉都灭
	var rec: Array = []
	mic.recording_changed.connect(func(on: bool) -> void: rec.append(on))
	mic.take([[MicSense.Cutter.LEVEL, 0.05], [MicSense.Cutter.HELD, 0.1]])
	mic.take([[MicSense.Cutter.LEVEL, 0.05], [MicSense.Cutter.HELD, 0.2]])
	_check("开了一段：亮一次", rec == [true])
	mic.take([[MicSense.Cutter.LEVEL, 0.0], [MicSense.Cutter.DONE, PackedByteArray([1, 2]), false]])
	_check("切下来了：灭", rec == [true, false])
	mic.take([[MicSense.Cutter.LEVEL, 0.05], [MicSense.Cutter.HELD, 0.1]])
	mic.take([[MicSense.Cutter.LEVEL, 0.0], [MicSense.Cutter.HELD, 0.0]])
	_check("响了一下、不要了：亮了又灭", rec == [true, false, true, false])
	mic.take([[MicSense.Cutter.LEVEL, 0.05], [MicSense.Cutter.HELD, 0.1]])
	mic.set_muted(true)
	_check("先别收（她在出声）：灭", rec == [true, false, true, false, true, false])
	mic.free()
	# 桌面的来源是耳朵（MicEars，不起子进程，假装它交回来一小块）：开着听时才建、让耳朵开麦克风，
	# 关了再开、换一个新的 MicSense 都接得上同一个耳朵
	var ears := Ears.new()
	root.add_child(ears)
	var block := PackedByteArray()
	block.resize(int(Protocol.SOUND_RATE * 0.1) * 2)
	var line := JSON.stringify({"mic": Marshalls.raw_to_base64(block)})
	for round in 2:
		var again := MicSense.new()
		again.ears = ears
		root.add_child(again)
		again.set_listening(true)
		_check("第 %d 个麦克风：来源是耳朵、耳朵的麦克风开了" % (round + 1),
			again._running and again._source is MicEars and ears._mic)
		ears._on_line(ears._gen, line)
		_check("第 %d 个麦克风：取到耳朵交来的" % (round + 1), again._source.take().size() == block.size() / 2)
		again.set_listening(false)
		_check("第 %d 个麦克风：关了，耳朵的麦克风也关了" % (round + 1), not again._running and not ears._mic)
		again.set_listening(true)
		_check("第 %d 个麦克风：关了再开" % (round + 1), again._running and ears._mic)
		again.set_listening(false)
		again.free()
	ears.free()
	print("mic_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _check(label: String, ok: bool) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)
