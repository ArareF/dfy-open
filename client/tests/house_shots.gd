extends SceneTree
## 把桌面上"她不在这台"时的几样东西各画一张，存成 PNG 看样子（11-22）：小房子（门灯五种颜色、夜里、断开时灰掉）、
## 立牌（平时、有事、展开成板子）、单击房子看到的屋里（她的七种样子，白天、夜里各一张）。浅色、深色的桌面各摆一遍。
## 不连身体、不问监视器：她的状态是照监视器那份数据的样子编的。要开窗口，不能 --headless。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --path . --resolution 1280x560 --script tests/house_shots.gd -- <输出目录>

const DESKS := [Color("#e3e8ef"), Color("#1d2738")]
const CELL := Vector2(210.0, 250.0)

var host: Control
var out := ""


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.is_empty():
		printerr("house_shots: 要给输出目录")
		quit(2)
		return
	out = args[0].path_join("")
	host = Control.new()
	host.set_anchors_preset(Control.PRESET_FULL_RECT)
	host.theme = UiStyle.build_theme()
	root.add_child(host)
	_run()


func _vitals(until: String, feel: Array, stages: Array, spend: float, errors := [], unsent = null) -> Dictionary:
	return Vitals.digest({"archive": true, "alive": {"ok": true, "last": "13:29", "ago": "不到一分钟"},
		"activity": {"label": "", "for": "二十来分钟", "until": until if until != "" else null, "scene": "rest"},
		"feel": {"vigor": feel[0], "energy": feel[1], "margin": feel[2], "stages": stages, "sick": null},
		"spend": {"today": spend}, "faults": {"send_failed": unsent}, "today": {"errors": errors},
		"session": {"state": "resting", "until": until, "next": until, "progress": 0.6, "late": false} if until != "" else {"state": "awake"}})


## 一座房子加它的立牌，摆在一格里（脚底在格子底边）
func _house(at: Vector2, look: AwayHouse.Look, night: bool, text: String, view: Dictionary, open := false) -> void:
	var house := AwayHouse.new()
	host.add_child(house)
	house.visible = true
	house.set_look(look)
	house.set_night(night)
	house.position = at + Vector2((CELL.x - house.size.x) / 2.0 - 20.0, CELL.y - house.size.y)
	if text == "":
		return
	var sign := HouseSign.new()
	host.add_child(sign)
	sign.visible = true
	sign.set_text(text)
	sign.show_vitals(view)
	sign.set_open(open)
	sign.size = sign.get_combined_minimum_size()
	sign.position = Vector2(house.position.x + house.size.x - UiStyle.HOUSE_SIGN_OVERLAP, at.y + CELL.y - sign.size.y)


func _room(at: Vector2, scene: String, night: bool) -> void:
	var room := RoomView.new()
	host.add_child(room)
	room.visible = true
	room.show_scene(scene, night)
	room.position = at


func _shot(name: String, wait := 0.6) -> void:
	await create_timer(wait).timeout
	for i in 4:
		await process_frame
	RenderingServer.force_draw()
	root.get_texture().get_image().save_png(out + name + ".png")
	print("saved ", name)
	for child in host.get_children():
		child.queue_free()
	await process_frame


func _desks() -> void:
	for k in DESKS.size():
		var desk := ColorRect.new()
		desk.color = DESKS[k]
		desk.position = Vector2(0.0, root.size.y / 2.0 * k)
		desk.size = Vector2(root.size.x, root.size.y / 2.0)
		host.add_child(desk)


func _run() -> void:
	await process_frame
	var rest := _vitals("14:15", [28.1, 59.1, 60.0], ["有点累", "舒服", "清醒"], 1.23)
	var busy := _vitals("", [64.0, 71.0, 17.0], ["歇够了", "有点多", "很乱"], 2.87,
		[{"at": 658, "where": "core", "fact": "想事情的时候脑子卡了一下"}])
	var sleep := _vitals("06:00", [46.0, 36.0, 96.0], ["舒服", "有点困", "清醒"], 5.31)
	# 1. 房子和立牌：门灯五种颜色、夜里、断开；上一排浅色桌面，下一排深色桌面
	root.size = Vector2i(1280, 560)
	_desks()
	for k in DESKS.size():
		var y := 15.0 + 280.0 * k
		_house(Vector2(0, y), AwayHouse.Look.ON, false, "歇着", rest)
		_house(Vector2(CELL.x, y), AwayHouse.Look.AWAY, true, "刷 B 站", busy)
		_house(Vector2(CELL.x * 2, y), AwayHouse.Look.MANUAL, false, "睡觉", sleep)
		_house(Vector2(CELL.x * 3, y), AwayHouse.Look.PRIVACY, false, "", rest)
		_house(Vector2(CELL.x * 4, y), AwayHouse.Look.OFFLINE, false, "", rest)
		_house(Vector2(CELL.x * 5, y), AwayHouse.Look.ON, false, "敲了门…", rest)
	await _shot("1_house")
	# 2. 立牌展开成板子：平常、出过错、消息没发出去、监视器够不着
	root.size = Vector2i(1280, 560)
	_desks()
	var unsent := _vitals("", [55.0, 50.0, 70.0], ["舒服", "舒服", "清醒"], 0.4, [], "12:40")
	for k in DESKS.size():
		var y := 15.0 + 280.0 * k
		_house(Vector2(0, y), AwayHouse.Look.ON, false, "歇着", rest, true)
		_house(Vector2(320, y), AwayHouse.Look.ON, false, "刷 B 站", busy, true)
		_house(Vector2(640, y), AwayHouse.Look.ON, false, "托 Claude 办事", unsent, true)
		_house(Vector2(960, y), AwayHouse.Look.ON, false, "歇着", Vitals.unreachable(rest), true)
	await _shot("2_board")
	# 3、4. 单击房子看到的屋里：一种样子一整张图，白天一套、夜里一套
	var scenes := ["rest", "idle", "phone", "desk", "studio", "scrapbook", "asleep", "没见过的"]  # 身体给的样子；不认识的是发呆那张
	for night: bool in [false, true]:
		root.size = Vector2i(1440, 720)
		var desk := ColorRect.new()
		desk.color = DESKS[1 if night else 0]
		desk.size = Vector2(1440, 720)
		host.add_child(desk)
		for k in scenes.size():
			_room(Vector2(10 + 358 * (k % 4), 10 + 350 * floori(k / 4.0)), scenes[k], night)
		await _shot("4_room_night" if night else "3_room_day")
	quit(0)
