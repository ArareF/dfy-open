extends SceneTree
## 给 tests/test_client_contract.py 用（两边对不对得上）：MicSense 切出来的段（喂假的采样，不开麦克风），照 Picker 交给
## 身体写字的样子拼成 ask（write_sound）消息，一行一条写到参数给的文件里；Python 那边交给身体真正的 _sound_pcm 校验。
## 顺带核对切段的规矩。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/mic_segments.gd -- <输出文件>

const LOUD := 0.1
const QUIET := 0.003  # 安静时的底噪

var _mores: Array[bool] = []  # 最近一次 _run 切出的各段：是不是说满上限切开的


func _init() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("mic_segments: 要给输出文件")
		quit(2)
		return
	var lines: Array[String] = []
	var failed := _check(lines)
	if failed != "":
		printerr("mic_segments: 切段不对：%s" % failed)
		quit(1)
		return
	var out := FileAccess.open(args[0], FileAccess.WRITE)
	if out == null:
		printerr("mic_segments: 写不了 %s" % args[0])
		quit(2)
		return
	for line in lines:
		out.store_line(line)
	out.close()
	print("mic_segments: %d 段" % lines.size())
	quit(0)


## 一段正弦：seconds 秒、幅度 amp
func _tone(seconds: float, amp: float) -> PackedFloat32Array:
	var out := PackedFloat32Array()
	out.resize(int(seconds * Protocol.SOUND_RATE))
	for i in out.size():
		out[i] = amp * sin(TAU * 220.0 * i / Protocol.SOUND_RATE)
	return out


## 依次喂进去（像麦克风那样一小批一小批），交回打好的段各多长（秒）；打好的消息接到 lines 后面
func _run(parts: Array, lines: Array[String]) -> Array[float]:
	var cutter := MicSense.Cutter.new()
	var lengths: Array[float] = []
	var held := 0.0
	_mores = []
	for part: PackedFloat32Array in parts:
		var at := 0
		while at < part.size():
			for event in cutter.feed(part.slice(at, at + 733)):
				if event[0] == MicSense.Cutter.HELD:
					held = event[1]
				elif event[0] == MicSense.Cutter.DONE:
					lengths.append(event[1].size() / float(Protocol.SOUND_RATE * 2))
					_mores.append(event[2])
					lines.append(JSON.stringify({"type": Protocol.T_ASK, "req": "a-test", "what": Protocol.ASK_WRITE_SOUND,
						"pcm": Marshalls.raw_to_base64(event[1])}))
			at += 733
	if lengths.is_empty() and held != 0.0:
		lengths.append(-held)  # 没送、还攒着：当成不对（下面比的时候对不上）
	return lengths


func _check(lines: Array[String]) -> String:
	var pad := UiStyle.MIC_PAD_SECONDS
	var said := _run([_tone(1.0, QUIET), _tone(2.0, LOUD), _tone(UiStyle.MIC_SILENCE_SECONDS + 1.0, QUIET)], lines)
	if said.size() != 1 or absf(said[0] - (2.0 + pad * 2.0)) > UiStyle.MIC_BLOCK_SECONDS / 2.0:
		return "说了 2 秒、静下来：该送一段，前后各留一点（得到 %s）" % [said]
	if _mores != [false]:
		return "静下来才切的一段不算他还在说（得到 %s）" % [_mores]
	if not _run([_tone(5.0, QUIET)], lines).is_empty():
		return "一直安静不该送"
	if not _run([_tone(1.0, QUIET), _tone(UiStyle.MIC_VOICED_MIN_SECONDS / 2.0, LOUD), _tone(UiStyle.MIC_SILENCE_SECONDS + 1.0, QUIET)], lines).is_empty():
		return "响了一下不该送"
	var long := _run([_tone(Protocol.SOUND_MAX_SECONDS * 2.0 + 5.0, LOUD), _tone(UiStyle.MIC_SILENCE_SECONDS + 1.0, QUIET)], lines)
	if long.size() != 3 or long[0] != float(Protocol.SOUND_MAX_SECONDS) or long[1] != float(Protocol.SOUND_MAX_SECONDS):
		return "一直有声音：到上限送一段（得到 %s）" % [long]
	if _mores != [true, true, false]:
		return "到上限切开的两段算他还在说，最后静下来的那段不算（得到 %s）" % [_mores]
	return ""

