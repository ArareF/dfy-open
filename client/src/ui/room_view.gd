class_name RoomView
extends Control
## 单击小房子：走到一楼那面玻璃门前，看屋里的她（11-22）。一种样子一整张画好的图（她在屋里哪儿、在干什么都画在里面）：
## 睡着蜷在懒人沙发上、歇着喝茶、看手机、在电脑前、翻本子、在麦克风前、在地毯上发呆。
## 每种样子白天、夜里各一张（夜里醒着屋里开着灯，白天睡着屋里没开灯），画哪张照这台的钟（Daylight），和她睡没睡无关。
## 她在干什么画成哪种样子由身体定（state 的 scene，dfy/core/labels.py），这里不留表；没给的、没有对应的图的是发呆那张。
## 只读身体广播的 state，不惊动她。再单击一下收回去。

var _picture := TextureRect.new()
var _shown := ""


func _ready() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	visible = false
	size = UiStyle.ROOM_SIZE
	_picture.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_picture.stretch_mode = TextureRect.STRETCH_SCALE
	_picture.size = size
	_picture.mouse_filter = Control.MOUSE_FILTER_IGNORE
	add_child(_picture)
	show_scene("", false)


func show_scene(scene: String, night: bool) -> void:
	var path := picture_for(scene, night)
	if path != _shown:
		_shown = path
		_picture.texture = load(path)


## 这种样子、这会儿该放哪张图；没给样子、没有这张图就是发呆那张
static func picture_for(scene: String, night: bool) -> String:
	var time := "night" if night else "day"
	var path := UiStyle.ROOM_PICTURE % [scene, time]
	return path if scene != "" and ResourceLoader.exists(path) else UiStyle.ROOM_PICTURE % [UiStyle.ROOM_SCENE_IDLE, time]
