class_name CharacterPack
extends RefCounted
## 形象包：读 assets/characters/<包名>/manifest.json，提供动作条目和 hello 的动作清单。
## manifest 格式见 docs/素材规范.md；具体素材怎么播由驱动决定。

const ROOT := "res://assets/characters/"
const MANIFEST := "manifest.json"
const STATES := "states"
const STATE_AWAKE := "awake"
const STATE_ASLEEP := "asleep"
const STATE_DISCONNECTED := "disconnected"
const REQUIRED_STATES := [STATE_AWAKE, STATE_ASLEEP, STATE_DISCONNECTED]
const STATE_ENTER := "enter"   # 可选（11-07）：来到这台时跳出来的那一下
const STATE_PEEK := "peek_%s"  # 可选（11-24）：她在这台时贴着屏幕的一条边探头看着他，四条边各一张（EDGES）；有就不用 awake、enter
const EDGES := ["left", "right", "top", "bottom"]
const STATE_LEAN := "lean_%s_%s"  # 可选（12-02）：贴着左边或右边、没在看他屏幕时背靠着那条边，按身体发的 scene 和边各一张；没有那个 scene 的用 idle 的
const LEAN_EDGES := ["left", "right"]
const LEAN_FALLBACK := "idle"
const STATE_HELD := "held"     # 可选（11-24）：他按着她拖的时候，被从背上拎起来的样子；条目的 grip 是拎着的那一点在帧上的位置
const DRIVER_FRAME := "frame"
const DRIVER_P2L := "p2l"

var dir := ""
var display_name := ""
var driver := ""
var face_size := Vector2.ZERO   # 脸层画布尺寸（像素），表情帧都按这个尺寸画
var face_anchor = null          # 身体帧上脸中心的默认位置；条目里的 face 可覆盖
var rig := ""                   # p2l 驱动：默认姿势（站着）的 .p2lrt 绑定，相对形象包根目录
var rig_rect := Rect2()         # p2l 驱动：帧画布在绑定画布上对应的矩形，两边按它对齐
var postures := {}              # p2l 驱动：其他姿势的绑定，名字 -> {"rig": 路径, "rig_rect": Rect2, "turned": 帧是不是转过 180 度的}；条目用 posture 选
var _entries := {}              # 类别 -> {名字: 条目}


static func list_packs() -> PackedStringArray:
	var result := PackedStringArray()
	for item in ResourceLoader.list_directory(ROOT):
		if item.ends_with("/"):
			result.append(item.trim_suffix("/"))
	return result


static func load_pack(pack_name: String) -> CharacterPack:
	var path := ROOT + pack_name + "/" + MANIFEST
	var text := FileAccess.get_file_as_string(path)
	if text == "":
		push_error("[avatar] 读不到形象包 manifest：%s（%s）" % [path, error_string(FileAccess.get_open_error())])
		return null
	var data = JSON.parse_string(text)
	if not data is Dictionary:
		push_error("[avatar] manifest 不是合法 JSON 对象：%s" % path)
		return null
	var pack := CharacterPack.new()
	pack.dir = ROOT + pack_name + "/"
	pack.display_name = str(data.get("name", pack_name))
	pack.driver = str(data.get("driver", ""))
	var fs = data.get("face_size", [0, 0])
	pack.face_size = Vector2(fs[0], fs[1])
	pack.face_anchor = data.get("face_anchor", null)
	pack.rig = str(data.get("rig", ""))
	var rr = data.get("rig_rect", [0, 0, 0, 0])
	pack.rig_rect = Rect2(rr[0], rr[1], rr[2], rr[3])
	var extra = data.get("postures", {})
	for posture in extra:
		var pr = extra[posture].get("rig_rect", [0, 0, 0, 0])
		pack.postures[str(posture)] = {"rig": str(extra[posture].get("rig", "")), "rig_rect": Rect2(pr[0], pr[1], pr[2], pr[3]),
			"turned": bool(extra[posture].get("turned", false))}
	pack._entries[STATES] = data.get(STATES, {})
	for category in Protocol.ACTION_CATEGORIES:
		var by_name := {}
		for item in data.get(category, []):
			by_name[str(item.get("name", ""))] = item
		pack._entries[category] = by_name
	pack._check()
	return pack


## 类别：states / 四类动作之一
func entry(category: String, name: String) -> Dictionary:
	return _entries.get(category, {}).get(name, {})


## 条目的场景道具：{"back": 路径, "front": 路径}，路径相对形象包根目录，图和身体帧同一画布；没有就是空字典
func scene(category: String, name: String) -> Dictionary:
	var value = entry(category, name).get("scene", {})
	return value if value is Dictionary else {}


func has_entry(category: String, name: String) -> bool:
	return _entries.get(category, {}).has(name)


func names(category: String) -> Array:
	return _entries.get(category, {}).keys()


## hello.actions：四类动作的名字（pose 带 about）
func hello_actions() -> Dictionary:
	var actions := {}
	for category in Protocol.ACTION_CATEGORIES:
		var list := []
		for name in names(category):
			var item := {"name": name}
			if category == Protocol.CAT_POSE:
				item["about"] = str(entry(category, name).get("about", ""))
			list.append(item)
		actions[category] = list
	return actions


func _check() -> void:
	if driver == DRIVER_P2L and (rig == "" or rig_rect.size.x <= 0.0):
		push_error("[avatar] 形象包 %s 用 p2l 驱动，但缺少 rig 或 rig_rect" % dir)
	for posture in postures:
		if postures[posture]["rig"] == "" or postures[posture]["rig_rect"].size.x <= 0.0:
			push_error("[avatar] 形象包 %s 的姿势 %s 缺少 rig 或 rig_rect" % [dir, posture])
	for category in _entries:
		for name in _entries[category]:
			var item: Dictionary = _entries[category][name]
			var posture := str(item.get("posture", ""))
			if driver == DRIVER_P2L and item.get("live") is Dictionary and posture != "" and not postures.has(posture):
				push_error("[avatar] 形象包 %s 的 %s「%s」要用姿势 %s 的绑定，但 postures 里没有" % [dir, category, name, posture])
	for state in REQUIRED_STATES:
		if not has_entry(STATES, state):
			push_error("[avatar] 形象包 %s 缺少必需状态 states.%s" % [dir, state])
	if not has_entry(Protocol.CAT_EXPRESSION, Protocol.EXPRESSION_DEFAULT):
		push_error("[avatar] 形象包 %s 的 expression 缺少「%s」" % [dir, Protocol.EXPRESSION_DEFAULT])
	for category in Protocol.LIMITED_CATEGORIES:
		if names(category).size() > Protocol.LIMIT_PER_CATEGORY:
			push_error("[avatar] 形象包 %s 的 %s 超过 %d 个，身体会拒收 hello" % [dir, category, Protocol.LIMIT_PER_CATEGORY])
	for name in names(Protocol.CAT_POSE):
		if str(entry(Protocol.CAT_POSE, name).get("about", "")) == "":
			push_error("[avatar] 形象包 %s 的 pose「%s」缺少 about" % [dir, name])
