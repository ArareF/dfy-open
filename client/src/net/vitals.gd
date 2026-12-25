class_name Vitals
extends Node
## 她的状态（11-21，手机端的摘要页）：隔一阵向服务器的监视器要一次它网页用的那份数据（Protocol.VITALS_ROUTE，
## 主机同通道地址、默认的 HTTPS 端口、不带令牌，只在 tailnet 里打得开），挑出摘要页要画的几样（digest）。
## 只读，不走通道：身体不知道有人在看，她也不知道。她屋里那一块的近景也从监视器拿（Protocol.PET_ROUTE），
## 拿到就存在手机上（user://pet/），以后联系不上也画得出来。存着的图每次打开应用头一回用到时再向服务器要一次，
## 服务器上换了新图就跟着换（发 picture_ready）；要不到就接着用存着的。

signal received(view: Dictionary)  # 新的一份，已经挑成摘要页要的样子（见 digest）
signal lost(reason: String)        # 这一次没要到（够不着服务器、回的不是那份数据）
signal picture_ready(name: String) # 一张图到了（picture 之前回过 null 的那张）

const PICTURE_DIR := "user://pet"
## 她在干什么画成屋里哪种样子由身体定（那份数据里的 activity.scene，和桌面屋里的同一份）；这里只有不看活动的两种
const SCENE_IDLE := "idle"    # 身体没说时：发呆那张
const SCENE_HOUSE := "house"  # 联系不上、病了、还没有档案：看不到屋里，画房子外面
const GAUGES := [["vigor", "体力", false], ["energy", "精力", false], ["margin", "脑子", true]]  # 字段、名字、是不是只有一头的

var _http := HTTPRequest.new()
var _pictures := HTTPRequest.new()
var _site := ""
var _active := false
var _asking := false
var _next_ms := 0
var _textures := {}  # 名字 → Texture2D
var _wanted: Array[String] = []  # 还没拿到的静帧，排着队一张张拿
var _stored := {}  # 名字 → 手机上存着的那份的指纹；这次打开用到过的才有（已经排队去对一遍了）
var _fetching := ""


func _ready() -> void:
	_http.timeout = UiStyle.VITALS_TIMEOUT_SECONDS
	add_child(_http)
	_http.request_completed.connect(_on_vitals)
	_pictures.timeout = UiStyle.VITALS_TIMEOUT_SECONDS
	add_child(_pictures)
	_pictures.request_completed.connect(_on_picture)


## 换了通道地址：马上重新要一次
func configure(body_url: String) -> void:
	_site = Protocol.site(body_url)
	_next_ms = 0


## 摘要页在眼前才问；进了面对面、退到后台就不问了。重新开始时马上问一次
func set_active(on: bool) -> void:
	_active = on
	if on:
		_next_ms = 0


func _process(_delta: float) -> void:
	if not _active or _asking or _site == "" or Time.get_ticks_msec() < _next_ms:
		return
	_next_ms = Time.get_ticks_msec() + int(UiStyle.VITALS_REFRESH_SECONDS * 1000.0)
	if _http.request(_site + Protocol.VITALS_ROUTE) == OK:
		_asking = true
	else:
		lost.emit("请求没发出去")


func _on_vitals(result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	_asking = false
	var data = JSON.parse_string(body.get_string_from_utf8()) if result == HTTPRequest.RESULT_SUCCESS and code == 200 else null
	if not data is Dictionary or not data.get("alive") is Dictionary:
		lost.emit("HTTP %d" % code if result == HTTPRequest.RESULT_SUCCESS else "结果 %d" % result)
		return
	received.emit(digest(data))


## 这种样子、白天还是夜里用哪张图（rest_day、house_night……）
static func picture_name(scene: String, night: bool) -> String:
	return "%s_%s" % [scene, "night" if night else "day"] if scene != "" else ""


## 一张图（picture_name 给的名字）。手上没有时回 null、去服务器拿，拿到了发 picture_ready
func picture(name: String) -> Texture2D:
	if name == "":
		return null
	if _textures.has(name):
		return _textures[name]
	var path := PICTURE_DIR.path_join(name + Protocol.PET_EXT)
	if FileAccess.file_exists(path):
		var bytes := FileAccess.get_file_as_bytes(path)
		var texture := _decode(bytes)
		if texture != null:
			_textures[name] = texture
			_stored[name] = hash(bytes)
			_wanted.append(name)  # 先画存着的，顺手向服务器再要一次：换了新图就跟上
			_fetch()
			return texture
	if not _wanted.has(name) and _fetching != name:
		_wanted.append(name)
		_fetch()
	return null


func _fetch() -> void:
	if _fetching != "" or _wanted.is_empty() or _site == "":
		return
	_fetching = _wanted.pop_front()
	if _pictures.request(_site + Protocol.PET_ROUTE + _fetching + Protocol.PET_EXT) != OK:
		_fetching = ""


func _on_picture(result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	var name := _fetching
	_fetching = ""
	var texture := _decode(body) if result == HTTPRequest.RESULT_SUCCESS and code == 200 else null
	if texture != null and _stored.get(name) != hash(body):  # 和存着的一样就不用换
		_stored[name] = hash(body)
		_textures[name] = texture
		DirAccess.make_dir_recursive_absolute(PICTURE_DIR)
		var f := FileAccess.open(PICTURE_DIR.path_join(name + Protocol.PET_EXT), FileAccess.WRITE)
		if f != null:
			f.store_buffer(body)
		picture_ready.emit(name)
	_fetch()  # 没拿到的这次就不画，下次要用时再试


static func _decode(bytes: PackedByteArray) -> Texture2D:
	var image := Image.new()
	if bytes.is_empty() or image.load_webp_from_buffer(bytes) != OK:
		return null
	return ImageTexture.create_from_image(image)


# ---- 从监视器的那份数据里挑出摘要页要画的 ----

## 摘要页画的那一份：
## scene（画成屋里哪种样子，或者房子外面；还不知道是空的）、label（她在干什么）、
## until（到几点，没有是空的）和 progress（走到哪了，0～1）、note（没有"到几点"时那一行写什么：做了多久、最后一次心跳）、
## gauges（三根指针：name、value 0～100、stage、hot 到了两头、tone 快到头是 warn 到头了是 bad、one 只有一头）、spend（今天花的，"$1.22"）、
## chip（出了事的那一条：bad 红的还是黄的、head、text；没事是空的）、stale（联系不上：数字是最后知道的，天画成灰的）、can_enter（面对面进不进得去）
static func digest(d: Dictionary) -> Dictionary:
	var view := blank()
	var alive: Dictionary = d["alive"]
	var activity: Dictionary = _dict(d.get("activity"))
	var session: Dictionary = _dict(d.get("session"))
	var feel: Dictionary = _dict(d.get("feel"))
	view["gauges"] = _gauges(feel)
	view["spend"] = "$%.2f" % _number(_dict(d.get("spend")).get("today"))
	if alive.get("ok") != true:
		view.merge({"scene": SCENE_HOUSE, "label": UiStyle.EYE_HOME_TEXT_DEAD, "stale": true, "can_enter": false,
			"note": UiStyle.EYE_HOME_TEXT_LAST % _text(alive.get("last")) if alive.get("last") != null else "",
			"chip": {"bad": true, "head": _text(alive.get("ago")), "text": UiStyle.EYE_HOME_TEXT_DEAD_CHIP}}, true)
		return view
	if d.get("archive") != true:
		view.merge({"scene": SCENE_HOUSE, "label": UiStyle.EYE_HOME_TEXT_NEW}, true)
		return view
	var sick: Dictionary = _dict(feel.get("sick"))
	if session.get("state") == "sick" and not sick.is_empty():
		view.merge({"scene": SCENE_HOUSE, "label": UiStyle.EYE_HOME_TEXT_SICK,
			"chip": {"bad": false, "head": _text(sick.get("since")), "text": _text(sick.get("what"))}}, true)
		return view
	var label := _text(activity.get("label"))
	view["label"] = label
	view["scene"] = _text(activity.get("scene"))
	if view["scene"] == "":  # 身体还是旧的、没给
		view["scene"] = SCENE_IDLE
	# 歇到、睡到几点有头有尾：写到几点、画一条走着的条；别的只知道做了多久
	var beat: Dictionary = session if not session.is_empty() else _dict(d.get("tick"))
	var until = session.get("until") if not session.is_empty() else activity.get("until")
	var next := _text(beat.get("next"))
	if until != null and next != "":
		view["until"] = next.get_slice(" ", next.get_slice_count(" ") - 1)  # 带日期的只要钟点
		view["progress"] = 1.0 if beat.get("late") == true else clampf(_number(beat.get("progress")), 0.0, 1.0)
	else:
		view["note"] = _text(activity.get("for"))
	view["chip"] = _trouble(d)
	return view


## 还什么都不知道时画的那一份（刚打开、还没问到）
static func blank() -> Dictionary:
	return {"scene": "", "label": "", "until": "", "progress": 0.0, "note": "",
		"gauges": [], "spend": "", "chip": {}, "stale": false, "can_enter": true}


## 这一次没问到：照最后知道的那一份画成"连不上"
static func unreachable(last: Dictionary) -> Dictionary:
	var view := last.duplicate(true)
	view.merge({"scene": SCENE_HOUSE, "label": UiStyle.EYE_HOME_TEXT_LOST, "until": "", "note": "",
		"stale": true, "can_enter": false,
		"chip": {"bad": true, "head": "", "text": UiStyle.EYE_HOME_TEXT_LOST_CHIP}}, true)
	return view


static func _gauges(feel: Dictionary) -> Array:
	var stages = feel.get("stages")
	if not stages is Array or stages.size() < GAUGES.size():
		return []
	var out := []
	for k in GAUGES.size():
		var value := clampf(_number(feel.get(GAUGES[k][0])), 0.0, 100.0)
		var one: bool = GAUGES[k][2]
		var hot := value < 20.0 or (not one and value >= 80.0)
		var ended := value <= 0.0 or (not one and value >= 100.0)
		# tone：快到头是 warn、到头了是 bad（和监视器网页的圆钮同一个分法），平常是空的
		out.append({"name": GAUGES[k][1], "value": value, "stage": str(stages[k]), "one": one,
			"hot": hot, "tone": "bad" if ended else "warn" if hot else ""})
	return out


## 出了事的那一条：消息没发出去（红）排在今天的报错（黄）前面；都没有是空的
static func _trouble(d: Dictionary) -> Dictionary:
	var faults: Dictionary = _dict(d.get("faults"))
	if faults.get("send_failed") != null:
		return {"bad": true, "head": _text(faults["send_failed"]), "text": UiStyle.EYE_HOME_TEXT_UNSENT}
	var errors = _dict(d.get("today")).get("errors")
	if errors is Array and not errors.is_empty() and errors[-1] is Dictionary:
		var at := int(_number(errors[-1].get("at")))  # 今天的第几分钟
		return {"bad": false, "head": "%02d:%02d" % [floori(at / 60.0), at % 60], "text": _text(errors[-1].get("fact"))}
	return {}


## 那份数据里没有的、是 null 的字段一律当空的（GDScript 的 or 只回真假，不能拿来填默认值）
static func _dict(value) -> Dictionary:
	return value if value is Dictionary else {}


static func _text(value) -> String:
	return "" if value == null else str(value)


static func _number(value) -> float:
	return float(value) if value is float or value is int else 0.0
