class_name Picker
extends Node
## 通话时挑。面对面有三条线，两头都开着才通：画面那一路要她开着看（call 的 see）、
## 他给了画面（give 的 image）；声音那一路要她开着听（hear）、他开着麦克风（sound）。
## 源头只管取样、切段，按自己的节奏交进来（桌面的截屏取样、手机的 CameraSense、两边的 MicSense、桌面录电脑声音的耳朵；
## 它们开不开看 wants_frames / wants_sound）。这里决定送什么：
## - 画面：和最近问过的那张比（送去的、问过"重要吗"的；判成不重要的也算，不然停在一个不重要的画面上每张都要再问），
##   变化过了 change_min 就留一格拼小图，并经身体问"重要吗"（before 是她上次看到的那张）；已经有一张重要的排着等送
##   就不问：到时候送的本来就是当下那张。是：拼成一份送去（主图、之前变化大的
##   几张拼的小图、攒着的字、这段时间的声音写成的字）；否：经身体写成一句攒着（一次只写一张）。问的时候她已经看到了一样新的
##   （心跳那一份）就不再送、不再写。这一路刚通（或换了画面、画面换了来源）的第一张不问、直接送（why first）。
##   节奏是她挑的专注度（call 的 min_gap / max_gap）：离上一份没到 min_gap，或者上一份她还没看到（身体回 saw 之前，
##   一直没回 BodyLink.ASK_GIVE_UP_MS 就不等了），判成重要的也先不送、不写字，只留在小图里；到了就补一份当下的
##   （中间的几格跟着小图走）。一直没送过、到了 max_gap，送一份当下的（why due）。他说话时（say_parts）带上当下的画面
##   和攒着的，也算送过一份。
## - 声音：一段先经身体写成字。麦克风录的、有人说话，就问"对她说的吗"，是就当他说的话送去（say，heard，带当下的画面；
##   这一段是说满上限切开的另带 more），否就攒进这段时间的声音，跟下一份走；电脑里放出来的（耳朵录的）只写成字攒着，不问。几段一起写、一起问，
##   放出去按录的先后：前面那段没有着落（送了、攒了、不要了），后面的先等着。只有声音一路通着时（她不看、他没给画面），
##   攒着的声音到了 max_gap 也单送一份（why due，不带图）。
## - 身体要一份（look，心跳）：当场拼一份回去（notes 为假时攒着的字留给下一份）。画面那一路通着、眼下没有能用的一张
##   （源头刚说没拍成、还没拍到），照实回没拍成，这段时间的声音照样带上。
## 两路各管各的：哪一路关了、换了画面（或画面换了来源：桌面改了不截名单，手机换了前后摄、转了方向），那一路攒着的丢掉，
## 还在问、还在拼的回来了也不要（各自的 gen）；另一路照旧。这段时间的声音在一份真发出去那一刻才取（拼的时候哪一路
## 从头来了都不会带错、丢掉），最多留 Protocol.SCENE_LINES_MAX 条、一共 PICK_NOTES_MAX_CHARS 个字。
## 身体同时只答 Protocol.ASK_BUSY_MAX 道、一分钟 Protocol.ASK_PER_MINUTE 次：画面那一路在问的到了 PICK_PICTURE_ASKS、
## 一分钟里问到 PICK_PICTURE_PER_MINUTE 就不问了，剩下的留给他的话；声音那一路问不了就排着等，身体说忙（busy）的
## 放回去再排，等太久的不问了。
## 漏了的照实数着，随下一份报（missed）：丢了几段（排太久没问成的声音、超了上限挤掉的字）、没写成几段
## （"重要吗"没问成、写成一句写失败的画面，没写成字的声音；写字的那头正忙、轮不上的不算，后面那一句会把画面写进去）、
## 那边没给看几次（源头没拍成）；两路从头来时丢掉的不算漏。
## 编 JPEG、拼小图、base64、拼成要发的文本都在工作线程里，主线程只比一下、问一下、发（声音的字、漏了的数在发的那一刻接上去）。

signal saying  # 一段人声判成对她说的、马上要当他的话送出去：界面先碰一下"我在"（别让 say 因为没亮被拒）
signal sound_pending(count: int)  # 麦克风录的还有几段在路上（切下来了、还没着落：送去、攒着、不要了）；电脑里放出来的不算
signal sound_lost  # 麦克风录的有一段没成（没写成字、排太久不要了）
signal picture_sent  # 一张画面送去了
signal scene_seen  # 正在等的那份收到了对得上的回执
signal picture_waiting(on: bool)  # 有一张判成重要的画面排着，等她看完上一份
signal heard_him(id: String, text: String)  # 一段人声判成对她说的、当他的话送出去了（界面把它排进他的话，id 是 say 的）


## 一张取样：缩到主图上限以内的图、比变化用的缩略图、几点取的（毫秒）、源头给的说明（桌面是截的那块屏 rect，
## 她框一块时按她看到的那张换算）。取好就不再改，工作线程只读它的图
class Shot:
	var img: Image
	var small: Image
	var at: int
	var meta: Dictionary

	func _init(from: Image, about: Dictionary, taken: int) -> void:
		img = ScenePack.fit_main(from)
		small = ScenePack.thumbnail(img)
		at = taken
		meta = about


var link: BodyLink
var change_min := UiStyle.PEEK_CHANGE_MIN  # 差多少算变了（手机设成 CAMERA_CHANGE_MIN）
var clock := Callable(Time, "get_ticks_msec")  # 现在几毫秒（测试换成假的钟）

var _on := false  # 通话开着
var _call_gen := 0  # 挂断后，上一通还在拼的那份不能取走新通话的声音
var _see := false  # 她那头收画面
var _hear := false  # 她那头收声音
var _min_gap := Protocol.CALL_MIN_GAP * 1000  # 两份之间最少隔多久（毫秒，她挑的专注度）
var _max_gap := Protocol.CALL_MAX_GAP * 1000  # 一直没送过，最多隔多久送一份当下的（毫秒）
var _last_at := 0  # 上一次给到她（送了一份、他说话时带过去）是几时（毫秒）
var _image := ""  # 他那头给的画面（Protocol.GIVE_* 或空）
var _sound := false  # 他那头开着麦克风
var _source := ""  # 他给的画面从哪来（桌面是不截名单，手机是哪个摄像头）：变了画面那一路也从头来

# 画面那一路
var _pic_key := ""  # 这一路现在通着的是哪种画面（不通是空的）：变了就从头来
var _pic_gen := 0  # 这一路从头来一次加一：问完、拼完回来时已经换了的，结果不要
var _now: Shot  # 最近一张取样；源头说没拍成就清掉，不拿旧的顶
var _shown: Shot  # 她看到的最新那张（问"重要吗"的 before；她框一块框在它上面）
var _base: Shot  # 新来的一张和它比变没变：最近送去的、问过"重要吗"的、或者排着时留了小图的那张
var _refusal := ""  # 源头最近一次没拍成的原因（拍成了就清掉）
var _cells: Array = []  # 变化大、还没送的几张：{img: Image（ScenePack.cell 缩好的）, at: 毫秒}
var _notes: Array = []  # 攒着的字：{at: 毫秒, text}
var _judged := {}  # 正在问"重要吗"的那一张：{now: Shot, before: Shot}；没在问是空的（这时来的变化只记下、不再问）
var _writing := false  # 正在写一句（一次只写一张）
var _pic_asks: Array[int] = []  # 画面那一路最近一分钟里问的时刻（毫秒）：不跟着从头来清掉，名额是身体那边算的
static var _scene_seq := 0  # 每份挑出来送的编号，换画面或重连时接着数
var _sent_id := ""
var _sent_at := 0  # 正在等的那份几时送的（毫秒）
var _owed := false  # 有判成重要的画面没送（没到 min_gap、上一份她还没看到）：能送了就补一份当下的

# 声音那一路
var _snd_open := false  # 这一路通着
var _snd_gen := 0
var _sounds: Array = []  # 这段时间的声音写成的字：{at: 毫秒, text, sound}
var _waiting: Array = []  # 排着等问的，按录的先后（seq）：{seq, at, since, pcm, room, more} 要写成字；{seq, at, since, text, sound, more} 要问对她说的吗
var _seq := 0  # 下一段声音的编号（按录的先后）
var _mine: Array[int] = []  # 麦克风录的、还没着落的那几段的编号（界面拿它的个数画"在等"）
var _out := 0  # 下一段该放出去的编号：它还没有着落，后面有了着落的先等着
var _done := {}  # 有了着落、还没轮到放出去的：seq -> {say: 他的话} / {sound: 这段时间的声音那一条} / {}（不要了）
var _calm_at := 0  # 身体说忙以后，到这时候（毫秒）才再问

var _missed := {"dropped": 0, "unwritten": 0, "refused": 0}  # 上一份发出去以后漏了的（随下一份报，报了清零）

var _tasks: Array[int] = []  # 工作线程里还没做完的（退出前等它们做完，不然退出时线程还在碰图）


## 身体开 / 关通话（call）：see / hear 是她那头收不收画面、声音；min_gap / max_gap 是她挑的节奏（秒），改了马上照新的算
func set_call(on: bool, see: bool, hear: bool, min_gap := Protocol.CALL_MIN_GAP, max_gap := Protocol.CALL_MAX_GAP) -> void:
	if on and not _on:
		_last_at = _ms()  # 节奏从通话开起算；之后只在真给到她时重新算，哪一路开关不动它
	if _on and not on:
		_call_gen += 1
		_sent_id = ""
		for key in _missed:
			_missed[key] = 0
	_on = on
	_see = see
	_hear = hear
	_min_gap = min_gap * 1000
	_max_gap = maxi(max_gap, min_gap) * 1000
	_settle()


## 他那头的开关：给不给画面（Protocol.GIVE_* 或空）、开没开麦克风；source 是画面从哪来（桌面的不截名单、
## 手机的摄像头和方向），变了之前的画面都不算数
func set_gives(image: String, sound: bool, source := "") -> void:
	_image = image
	_sound = sound
	_source = source
	_settle()


## 画面那一路通着（源头这时才取样）
func wants_frames() -> bool:
	return _on and _see and _image != ""


## 声音那一路通着（源头这时才录、才切）
func wants_sound() -> bool:
	return _on and _hear and _sound


## 源头取的一张（已经过截屏开关、名单、涂黑；多大都行，这里缩到主图上限以内）。meta 是源头的说明（桌面带截的那块屏）
func frame(img: Image, meta := {}) -> void:
	if not wants_frames() or img == null:
		return
	_refusal = ""
	_now = Shot.new(img, meta, _ms())
	if _shown == null:
		_send(Protocol.WHY_FIRST, "", true, _now)
		return
	if ScenePack.change(_base.small, _now.small) < change_min:
		return
	_keep_cell(_now)
	if _owed:  # 已经有一张重要的排着，能送了送的就是当下那张：再问不改变送不送，只留小图
		_base = _now
		return
	if not _judged.is_empty() or not _may_ask_picture():
		return
	_judged = {"now": _now, "before": _shown}
	var gen := _pic_gen
	var now_img := _now.img
	var before_img := _shown.img
	# "重要吗"只看两张低分辨率的图（身体那边也是按低分辨率问）；编 JPEG 在工作线程里，交回来的只有编好的字
	_work(func() -> void:
		var payload := {"before": ScenePack.small(before_img, UiStyle.PICK_ASK_PIXELS),
			"now": ScenePack.small(now_img, UiStyle.PICK_ASK_PIXELS)}
		_ask_important.call_deferred(gen, payload))


## 源头这次没拍成（截屏开关关着、名单里的程序在前台、没亮信号、拍不成）：之前那张不再算眼下的，身体要一份时照实回
func refused(reason: String) -> void:
	if wants_frames():
		_missed["refused"] += 1
	_refusal = reason
	_now = null


## 源头切好的一段声音（16 位单声道 Protocol.SOUND_RATE 的裸 PCM，有声音的那段）。
## from_room：麦克风录的（他这边的声音）；为假是电脑里放出来的，只写成字攒着。
## more：这一段是说满上限切开的，他还在说（MicSense 的 cut）；当他的话送去时照实带上，身体等下一段接上
func sound(pcm: PackedByteArray, from_room := true, more := false) -> void:
	if not wants_sound() or pcm.is_empty():
		return
	var now := _ms()
	var started := now - pcm.size() * 1000 / (2 * Protocol.SOUND_RATE)  # 这一段从哪一刻录起：他开口的时刻
	_queue({"seq": _seq, "at": now, "since": now, "pcm": pcm, "room": from_room, "more": more, "started": started})
	if from_room:
		_mine.append(_seq)
	_seq += 1
	sound_pending.emit(_mine.size())
	_pump()


## 身体要一份当下的（look，心跳）：画面那一路通着就带眼下那张；notes 为假时攒着的字留给下一份
func look(req: String, notes: bool) -> void:
	if not _on:
		_send_text({"req": req, "refused": Protocol.REFUSED_FAILED})
		return
	if wants_frames() and _now == null:
		_send_text(_with_sounds({"req": req, "refused": _refusal if _refusal != "" else Protocol.REFUSED_FAILED}))
		return
	_send("", req, notes, _now if wants_frames() else null)


## 他说话时跟着这句一起给她的（say 的 image、board、notes、sound）：画面那一路通着、眼下有一张，就带当下的画面和
## 之前变化大的几张拼的小图；攒着的字、这段时间的声音写成的字也一起带上。带了就算给到她了：节奏从这时重新算，
## 攒着的清掉，她看到的就是这张。通话没开、什么都没攒着是空的
func say_parts() -> Dictionary:
	var out := {}
	var now_ms := _ms()
	if wants_frames() and _now != null:
		out["image"] = ScenePack.part(_now.img)
		var b := ScenePack.board(_board_cells(_now, now_ms))
		if b != null:
			out["board"] = ScenePack.part(b)
		_took(_now)
	if not _notes.is_empty():
		out["notes"] = _lines(_notes, now_ms)
		_notes.clear()
	if not _sounds.is_empty():
		out["sound"] = _take_sounds()
	if _on:
		_last_at = now_ms
		_owe(false)
	return out


## 她看到的最新那张，源头给的说明（她框一块时按它换算；没看到过是空的）
func shown_meta() -> Dictionary:
	return _shown.meta if _shown != null else {}


func _process(_delta: float) -> void:
	if not _waiting.is_empty():
		_pump()
	_catch_up()


## 两路各自通没通、画面换没换：变了的那一路从头来
func _settle() -> void:
	var key := "%s|%s" % [_image, _source] if wants_frames() else ""
	if key != _pic_key:
		_pic_key = key
		_reset_picture()  # 画面那一路新通的第一张不等节奏，直接送
	var open := wants_sound()
	if open != _snd_open:
		_snd_open = open
		_reset_sound()


## 画面那一路还能不能问：问得了，同时在问的没到 PICK_PICTURE_ASKS、一分钟里没问到 PICK_PICTURE_PER_MINUTE
## （剩下的名额留给声音那一路）
func _may_ask_picture() -> bool:
	var now := _ms()
	while not _pic_asks.is_empty() and now - _pic_asks[0] > 60000:
		_pic_asks.pop_front()
	return link.can_ask() and link.asking() < UiStyle.PICK_PICTURE_ASKS and _pic_asks.size() < UiStyle.PICK_PICTURE_PER_MINUTE


func _ask_important(gen: int, payload: Dictionary) -> void:
	if gen != _pic_gen:
		return
	if not link.ask(Protocol.ASK_IMPORTANT, payload, func(answer: Dictionary) -> void: _on_important(gen, answer)):
		_judged = {}
		return
	_pic_asks.append(_ms())


func _on_important(gen: int, answer: Dictionary) -> void:
	if gen != _pic_gen or _judged.is_empty():
		return
	var now: Shot = _judged["now"]
	var before: Shot = _judged["before"]
	_judged = {}
	if answer.has("error"):  # 没问成（身体忙、断线、一直没回）：下一张照样和原来那张比，再问；这一张算没写成
		_missed["unwritten"] += 1
		return
	if _shown.at >= now.at:  # 问的时候她已经看到了一样新的（心跳要的那一份）：这张不再送、不再写
		return
	if now.at > _base.at:
		_base = now  # 判过了：之后和它比
	if answer.get("yes", false) == true:
		if _may_send():
			_send(Protocol.WHY_CHANGED, "", true, now)
		else:
			_owe(true)  # 没到 min_gap、上一份她还没看到：这张只留在小图里，能送了再补一份当下的（_catch_up）
		return
	if _writing or not _may_ask_picture():
		return  # 写字的那头正忙、名额不够：轮不上不算漏，后面那一句会把画面写进去
	_writing = true
	var now_img := now.img
	var before_img := before.img
	var at := now.at
	_work(func() -> void:
		var payload := {"now": ScenePack.small(now_img, UiStyle.PICK_WRITE_PIXELS),
			"before": ScenePack.small(before_img, UiStyle.PICK_WRITE_PIXELS)}
		_ask_written.call_deferred(gen, at, payload))


func _ask_written(gen: int, at: int, payload: Dictionary) -> void:
	if gen != _pic_gen:
		return
	if not link.ask(Protocol.ASK_WRITE_PICTURE, payload,
			func(written: Dictionary) -> void: _on_written_picture(gen, at, written)):
		_writing = false
		return  # 问不出去（名额满了、断着）：同上，不算漏
	_pic_asks.append(_ms())


func _on_written_picture(gen: int, at: int, answer: Dictionary) -> void:
	if gen != _pic_gen:
		return
	_writing = false
	var text := str(answer.get("text", "")).strip_edges()
	if text == "":
		_missed["unwritten"] += 1  # 没写成（出错、写回来是空的）
		return
	if _shown != null and at == _shown.at:
		return  # 写的时候这一张已经当主图送去了：不用再给字
	_notes.append({"at": at, "text": text.left(Protocol.SCENE_TEXT_MAX_CHARS)})
	_trim_notes()


## 送去的那一份她还没看到：身体回 saw 之前都算；等了 BodyLink.ASK_GIVE_UP_MS 还没回就不等了（回丢了、身体不认这条）
func _awaited() -> bool:
	return _sent_id != "" and _ms() - _sent_at <= BodyLink.ASK_GIVE_UP_MS


## 这会儿能挑一份送给她：上一份她看到了，离上一次给到她过了 min_gap
func _may_send() -> bool:
	return not _awaited() and _ms() - _last_at >= _min_gap


## 每一帧看一眼节奏：攒着重要的画面、能送了就补一份当下的；一直没送过、到了 max_gap 就送一份当下的
## （眼下有画面时是画面；没有画面（只有声音一路通着、源头这会儿没拍成）时是攒着的声音）
func _catch_up() -> void:
	if not _on or not _may_send():
		return
	var due := _ms() - _last_at >= _max_gap
	if wants_frames() and _now != null:
		if _shown == null:
			return  # 还没送过第一张：它自己会直接送
		if _owed and _now.at > _shown.at:
			_send(Protocol.WHY_CHANGED, "", true, _now)
		elif due:
			_send(Protocol.WHY_DUE, "", true, _now)
	elif wants_sound() and due and not _sounds.is_empty():
		_send(Protocol.WHY_DUE, "", true, null)


## 有没有一张重要的画面排着等她看（变了才说）
func _owe(on: bool) -> void:
	if on == _owed:
		return
	_owed = on
	picture_waiting.emit(on)


## 身体说她看到上一份了（saw）：攒着重要的画面、也过了 min_gap，就补一份当下的（没过的等 _catch_up）
func saw(id: String) -> void:
	if id != _sent_id or not _awaited():
		return
	_sent_id = ""
	scene_seen.emit()
	_catch_up()


## 声音那一路排着的一步步问：先来的先问，问不了就等下一帧；排太久的不问了
func _pump() -> void:
	while not _waiting.is_empty():
		var step: Dictionary = _waiting[0]
		if _ms() - int(step["since"]) > int(UiStyle.PICK_SOUND_WAIT_SECONDS * 1000.0):
			_waiting.pop_front()
			if step.has("text"):  # 写成了字、没来得及问对她说的吗：当这段时间的声音攒着
				_resolve(step, {"sound": _heard(step, step["text"], step["sound"])})
			else:
				push_warning("[picker] 一段声音排了太久没问成，不要了")
				_missed["dropped"] += 1
				if step.get("room", false):
					sound_lost.emit()
				_resolve(step, {})
			continue
		if _ms() < _calm_at or not link.can_ask():
			return
		_waiting.pop_front()  # 先拿出来再问：答案当场回来时（断线）回调可能往队里放东西
		if not _ask_step(step):
			_queue(step)
			return


func _ask_step(step: Dictionary) -> bool:
	var gen := _snd_gen
	if step.has("pcm"):
		# 带上是哪一路录的：身体按它挑耳朵，麦克风录的先听有没有人声
		return link.ask(Protocol.ASK_WRITE_SOUND, {"pcm": Marshalls.raw_to_base64(step["pcm"]),
				"from": Protocol.SOUND_FROM_ROOM if step["room"] else Protocol.SOUND_FROM_COMPUTER},
			func(answer: Dictionary) -> void: _on_written_sound(gen, step, answer))
	return link.ask(Protocol.ASK_TO_HER, {"text": step["text"], "sound": step["sound"]},
		func(answer: Dictionary) -> void: _on_to_her(gen, step, answer))


func _on_written_sound(gen: int, step: Dictionary, answer: Dictionary) -> void:
	if gen != _snd_gen:
		return
	if answer.get("busy", false) == true:  # 身体这会儿忙：放回去，隔一会儿再问（等多久照原来的算）
		_busy(step)
		return
	if answer.has("error"):
		_missed["unwritten"] += 1
		if step["room"]:
			sound_lost.emit()
		_resolve(step, {})
		return
	var text := str(answer.get("text", "")).strip_edges()
	var heard := str(answer.get("sound", "")).strip_edges()
	if text == "" or not step["room"]:  # 没人说话，或者是电脑里放出来的：只当这段时间的声音攒着
		_resolve(step, {"sound": _heard(step, text, heard)} if text != "" or heard != "" else {})
		return
	_queue({"seq": step["seq"], "at": step["at"], "since": _ms(), "text": text, "sound": heard,
		"more": step["more"], "room": true, "started": step["started"]})


func _on_to_her(gen: int, step: Dictionary, answer: Dictionary) -> void:
	if gen != _snd_gen:
		return
	if answer.get("busy", false) == true:
		_busy(step)
		return
	if answer.get("yes", false) == true and not answer.has("error"):
		_resolve(step, {"say": step["text"], "more": step["more"], "started": step["started"]})
		return
	_resolve(step, {"sound": _heard(step, step["text"], step["sound"])})


## 一段声音写成的字，攒进这段时间的声音：带上是哪一路录的（room 麦克风、computer 电脑里放出来的，11-26）
func _heard(step: Dictionary, text: String, heard: String) -> Dictionary:
	return {"at": step["at"], "text": text, "sound": heard,
		"from": Protocol.SOUND_FROM_ROOM if step.get("room", true) else Protocol.SOUND_FROM_COMPUTER}


## 身体说忙：这一段放回去，声音那一路隔 PICK_BUSY_RETRY_SECONDS 再问
func _busy(step: Dictionary) -> void:
	_calm_at = _ms() + int(UiStyle.PICK_BUSY_RETRY_SECONDS * 1000.0)
	_queue(step)


## 排进等着问的那一队：按录的先后（seq），先录的先问
func _queue(step: Dictionary) -> void:
	var i := 0
	while i < _waiting.size() and int(_waiting[i]["seq"]) < int(step["seq"]):
		i += 1
	_waiting.insert(i, step)


## 一段声音有了着落：记下，按录的先后放出去（前面那段还没着落，后面的先等着）
func _resolve(step: Dictionary, result: Dictionary) -> void:
	_done[int(step["seq"])] = result
	while _done.has(_out):
		var r: Dictionary = _done[_out]
		_done.erase(_out)
		_mine.erase(_out)
		_out += 1
		if r.has("say"):
			saying.emit()  # 先亮"我在"，再发
			var id := link.send_say(r["say"], say_parts(), true, r["more"], int(r["started"]))
			if id != "":
				heard_him.emit(id, r["say"])
		elif r.has("sound"):
			_sounds.append(r["sound"])
			_trim_sounds()
	sound_pending.emit(_mine.size())


## 拼一份发出去：why 是 Protocol.WHY_*（回 look 时为空，带 req）；with_notes 为假时攒着的字留着。
## main 是这一份的主图（画面那一路不通是 null）：比她看到过的新，就成了她看到的那张（下一次问"重要吗"的 before）；
## 小图拼主图之前变化大的那几张，之后的留给下一份
func _send(why: String, req: String, with_notes: bool, main: Shot) -> void:
	var now_ms := _ms()
	var cells: Array = []
	if main != null:
		cells = _board_cells(main, now_ms)
		_took(main)
	var notes: Array = _lines(_notes, now_ms) if with_notes else []
	if with_notes:
		_notes.clear()
	_last_at = now_ms
	if main != null:
		_owe(false)
	var head := {}
	if why != "":
		head["why"] = why
		_scene_seq += 1
		_sent_id = "%s%d" % [Protocol.SCENE_ID_PREFIX, _scene_seq]
		head["id"] = _sent_id
		_sent_at = now_ms  # 挑出来送的一份：她看到之前不再送下一份（回身体要的那一份不算，它当场就给她）
	if req != "":
		head["req"] = req
	if main != null:
		picture_sent.emit()
	var main_img: Image = main.img if main != null else null
	var gen := _pic_gen if main != null else -1
	var call_gen := _call_gen
	_work(func() -> void:
		var payload := head.duplicate()
		if main_img != null:
			payload["main"] = ScenePack.part(main_img)
			var b := ScenePack.board(cells)
			if b != null:
				payload["board"] = ScenePack.part(b)
		payload["notes"] = notes
		_deliver.call_deferred(BodyLink.scene_text(payload), gen, req, call_gen))


## 拼好了：这时才接上这段时间的声音写成的字（拼的时候声音那一路从头来了，旧的已经清掉，带不上）。带着画面、
## 拼的时候画面那一路从头来了（他收回了画面、换了画面）的不送：身体要的那一份，画面那一路关了就回一份不带图、
## 带着声音的字的，还开着（换了来源）就照实回没拍成、照样带着声音的字；不是身体要的，声音的字留着跟下一份走
func _deliver(text: String, gen: int, req: String, call_gen: int) -> void:
	if call_gen != _call_gen:
		return
	if gen == -1 or gen == _pic_gen:
		var tail := ",%s:%s" % [JSON.stringify("sound"), JSON.stringify(_take_sounds())]
		var missed := _take_missed()
		if not missed.is_empty():
			tail += ",%s:%s" % [JSON.stringify("missed"), JSON.stringify(missed)]
		link.send_scene_text("%s%s}" % [text.left(-1), tail])
		return
	if req == "":
		return
	if wants_frames():
		_send_text(_with_sounds({"req": req, "refused": _refusal if _refusal != "" else Protocol.REFUSED_FAILED}))
	else:
		_send_text(_with_sounds({"req": req, "notes": []}))


## 这段时间的声音写成的字，写成协议的样子取走（取了就清掉）
func _take_sounds() -> Array:
	var out := _lines(_sounds, _ms())
	_sounds.clear()
	return out


## 上一份以后漏了的几个数（只带不是 0 的），取了就清零
func _take_missed() -> Dictionary:
	var out := {}
	for k in _missed:
		if _missed[k] > 0:
			out[k] = _missed[k]
		_missed[k] = 0
	return out


## 一份不带图的（回身体要的那份）：接上这段时间的声音、漏了的数
func _with_sounds(payload: Dictionary) -> Dictionary:
	payload["sound"] = _take_sounds()
	var missed := _take_missed()
	if not missed.is_empty():
		payload["missed"] = missed
	return payload


func _send_text(payload: Dictionary) -> void:
	link.send_scene_text(BodyLink.scene_text(payload))


## 攒着的字写成协议的样子：[{ago, text(, sound, from)}]，最多 SCENE_LINES_MAX 条（留新的），ago 是送出前几秒
static func _lines(items: Array, now_ms: int) -> Array:
	var out: Array = []
	for it in items.slice(maxi(0, items.size() - Protocol.SCENE_LINES_MAX)):
		var line := {"ago": clampi((now_ms - int(it["at"])) / 1000, 0, Protocol.SCENE_AGO_MAX),
			"text": str(it.get("text", "")).left(Protocol.SCENE_TEXT_MAX_CHARS)}
		if it.has("sound"):
			line["sound"] = str(it["sound"]).left(Protocol.SCENE_TEXT_MAX_CHARS)
		if it.has("from"):
			line["from"] = it["from"]
		out.append(line)
	return out


## 小图每格标的时刻：本机的钟，HH:MM:SS（毫秒差换算到现在的钟上）
static func _clock(at_ms: int, now_ms: int) -> String:
	var t := Time.get_unix_time_from_system() - (now_ms - at_ms) / 1000.0
	var d := Time.get_datetime_dict_from_unix_time(int(t) + _utc_offset())
	return "%02d:%02d:%02d" % [d["hour"], d["minute"], d["second"]]


static func _utc_offset() -> int:
	return int(Time.get_time_zone_from_system().get("bias", 0)) * 60


## 变化大的一张留着拼小图：在主线程里缩成一格（只在画面变了时缩一次，几毫秒）
func _keep_cell(shot: Shot) -> void:
	_cells.append({"img": ScenePack.cell(shot.img), "at": shot.at})
	while _cells.size() > UiStyle.PICK_CELLS_MAX:
		_cells.pop_front()


## 主图之前变化大的那几格（标上时刻）拿去拼小图；主图之后的留着给下一份
func _board_cells(main: Shot, now_ms: int) -> Array:
	var cells: Array = []
	var later: Array = []
	for c in _cells:
		if int(c["at"]) < main.at:
			cells.append({"img": c["img"], "label": _clock(int(c["at"]), now_ms)})
		elif int(c["at"]) > main.at:
			later.append(c)
	_cells = later
	return cells


## 这张给到她了：成了她看到的那张（下一次问"重要吗"的 before）、之后和它比；它自己要是也写成了字，不带（她这就看到它了）
func _took(main: Shot) -> void:
	if _shown == null or main.at >= _shown.at:
		_shown = main
	if _base == null or main.at >= _base.at:
		_base = main
	_notes = _notes.filter(func(n: Dictionary) -> bool: return int(n["at"]) != main.at)


func _ms() -> int:
	return int(clock.call())


## 这段时间的声音写成的字：一份最多带 SCENE_LINES_MAX 条、一共 PICK_NOTES_MAX_CHARS 个字（同攒着的字），满了丢早的
func _trim_sounds() -> void:
	var total := 0
	for x in _sounds:
		total += str(x.get("text", "")).length() + str(x.get("sound", "")).length()
	while _sounds.size() > 1 and (_sounds.size() > Protocol.SCENE_LINES_MAX or total > UiStyle.PICK_NOTES_MAX_CHARS):
		var x: Dictionary = _sounds.pop_front()
		total -= str(x.get("text", "")).length() + str(x.get("sound", "")).length()
		_missed["dropped"] += 1


## 攒着的字最多 SCENE_LINES_MAX 条、一共 PICK_NOTES_MAX_CHARS 个字，满了丢早的
func _trim_notes() -> void:
	var total := 0
	for n in _notes:
		total += str(n["text"]).length()
	while _notes.size() > Protocol.SCENE_LINES_MAX or total > UiStyle.PICK_NOTES_MAX_CHARS:
		total -= str(_notes.pop_front()["text"]).length()
		_missed["dropped"] += 1


## 交给工作线程做一件事，记下编号；做完的顺手收掉（wait_for_task_completion：做完了的当场返回。只看做没做完、
## 不收的话池子里一直留着它，Godot 退出时会崩，11-19 量出来的）
func _work(task: Callable) -> void:
	var running: Array[int] = []
	for id in _tasks:
		if WorkerThreadPool.is_task_completed(id):
			WorkerThreadPool.wait_for_task_completion(id)
		else:
			running.append(id)
	_tasks = running
	_tasks.append(WorkerThreadPool.add_task(task))


func _exit_tree() -> void:
	for id in _tasks:
		WorkerThreadPool.wait_for_task_completion(id)
	_tasks.clear()


## 画面那一路从头来（关了、新通了、换了画面）：攒着的丢掉，还在问、还在拼的回来了也不要；下一张直接送
func _reset_picture() -> void:
	_pic_gen += 1
	_now = null
	_shown = null
	_base = null
	_refusal = ""
	_cells.clear()
	_notes.clear()
	_judged = {}
	_writing = false
	_sent_id = ""
	_owe(false)


## 声音那一路从头来（关了、新通了）：攒着的、排着的丢掉，还在问的回来了也不要
func _reset_sound() -> void:
	_snd_gen += 1
	_sounds.clear()
	_waiting.clear()
	_done.clear()
	_seq = 0
	_out = 0
	_mine.clear()
	sound_pending.emit(0)
	_calm_at = 0
