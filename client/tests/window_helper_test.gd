extends SceneTree
## 真起窗口清单助手（src/senses/window_helper.ps1，照 ScreenSampler 的起法），核对它只给护隐私要的那几样：
## 回包只有 windows、front、ms，每个窗口只有 rect 和 listed（没有标题、进程名）；名单是空的什么窗口都不列、front 是 clear；
## rect 是整数并且都在要的那块里。另起 tests/fake_windows.ps1 在所有屏外面开几个他看不到的小窗口（普通的、工具窗口、
## 置顶不抢焦点的、半透明点击穿透的，都没有标题；还有整个透明的、没显示出来的）：名单写那个进程时前四个一个不落、
## 后两个不列，名单的大小写、.exe 不管；宽高为 0 的屏照常回空清单；请求坏了（没有 screen、名单写坏了）非零退出。
## 取的是这台电脑上真的窗口，只打印个数和毫秒，不打印标题、进程名。无界面跑时 Godot 拿不到屏幕，"这块屏"用自己给的矩形。
## 跑法见 client/CLAUDE.md。

const EVERYWHERE := [-32768, -32768, 65536, 65536]
const FAKE_RES := "res://tests/fake_windows.ps1"
const FAKE_LIFE_SECONDS := 60  # 假窗口最多活多久（测试中途死了它自己退）
const FAKE_APP := "PowerShell.EXE "  # 假窗口那个进程（PowershellHelper 起的 Windows PowerShell），故意写成大写、带 .exe 和空格
const NOBODY := "no_such_program_here"
const EXIT_WAIT_MS := 5000  # 请求坏了等它退出最多多久
const REPLY_KEYS := ["front", "ms", "windows"]
const WINDOW_KEYS := ["listed", "rect"]

var _ok := true


func _init() -> void:
	var proc := ScreenSampler.spawn_helper()
	_check(not proc.is_empty(), "助手起不来")
	if proc.is_empty():
		quit(1)
		return
	var stdio: FileAccess = proc.stdio
	_check(stdio.get_line().strip_edges() == "ready", "第一行不是 ready")
	var nobody := _ask(stdio, EVERYWHERE, [])
	_check_reply(nobody, EVERYWHERE, "名单是空的")
	_check(nobody.get("windows", [1]).is_empty(), "名单是空的时什么窗口都不列")
	_check(nobody.get("front") == "clear", "名单是空的：front 是 clear")
	# 名单里的程序没开着时整片桌面也不一定是空的：取不到进程名的窗口（别的用户、SYSTEM 的）算名单程序的。只在假窗口那一块查
	var count := _fakes(stdio)
	var flat := _ask(stdio, [0, 0, 0, 0], [FAKE_APP])  # 屏幕刚拔掉时 Godot 可能给 0
	_check_reply(flat, [0, 0, 0, 0], "宽高为 0")
	_check(flat.get("windows", [1]).is_empty(), "宽高为 0 的屏回空清单，不退出")
	OS.kill(proc.pid)
	_bad_request({"screen": "没有屏", "blocklist": []}, "没有 screen")
	_bad_request({"screen": [0, 0, 10, 10], "blocklist": [1]}, "名单里有不是字符串的")
	print("window_helper_test: %s（名单写 PowerShell 时整片桌面列了 %s 个窗口，取一次 %s 毫秒）"
		% ["通过" if _ok else "失败", count[0], count[1]])
	quit(0 if _ok else 1)


## 起假窗口，名单写它那个进程问它们那一块、问整片桌面：该列的一个不落，不该列的不列。回 [整片桌面列了几个, 毫秒]
func _fakes(stdio: FileAccess) -> Array:
	var fake := PowershellHelper.spawn(FAKE_RES, [str(FAKE_LIFE_SECONDS)])
	_check(not fake.is_empty(), "假窗口起不来")
	if fake.is_empty():
		return ["?", "?"]
	var made = JSON.parse_string(fake.stdio.get_line())
	if not made is Dictionary:
		var err := ""
		while fake.stderr.get_error() == OK:
			err += fake.stderr.get_line() + " "
		_check(false, "假窗口没开成：%s" % err.strip_edges().left(300))
		OS.kill(fake.pid)
		return ["?", "?"]
	var area := [roundi(made.area[0]), roundi(made.area[1]), roundi(made.area[2]), roundi(made.area[3])]
	var want := []  # 该列成名单程序窗口的 rect
	var never := []  # 不该列的
	for f in made.windows:
		(want if f.listed else never).append(_rect(f.rect))
	var there := _ask(stdio, area, [FAKE_APP])
	_check_reply(there, area, "假窗口那一块")
	var got := []
	for w in there.get("windows", []):
		_check(w is Dictionary and w.get("listed") is bool and w.listed, "假窗口那一块只有名单程序的窗口（那里没有别的窗口挡着）")
		if w is Dictionary and w.get("rect") is Array:
			got.append(_rect(w.rect))
	for f in made.windows:
		var r := _rect(f.rect)
		if f.listed:
			_check(r in got, "名单程序的%s窗口要列出来：%s" % [f.kind, r])
		else:
			_check(not r in got, "名单程序的%s窗口画不出东西，不列" % f.kind)
	_check(got.size() == want.size(), "假窗口那一块列了 %d 个，该是 %d 个" % [got.size(), want.size()])
	var other := _ask(stdio, area, [NOBODY])
	_check(other.get("windows", [1]).is_empty(), "名单里没有它：假窗口一个都不列")
	var all := _ask(stdio, EVERYWHERE, [FAKE_APP])
	_check_reply(all, EVERYWHERE, "整片桌面")
	var listed := []
	for w in all.get("windows", []):
		if w is Dictionary and w.get("listed") is bool and w.listed and w.get("rect") is Array:
			listed.append(_rect(w.rect))
	for r in want:
		_check(r in listed, "整片桌面也列出名单程序的每个窗口（不设上限）：%s" % r)
	for r in never:
		_check(not r in listed, "整片桌面也不列画不出东西的")
	OS.kill(fake.pid)
	return [all.get("windows", []).size(), all.get("ms", "?")]


## 请求坏到读不了：写 stderr、非零退出，stdout 上没有别的（先等它退出再读，读不会卡住）
func _bad_request(request: Dictionary, label: String) -> void:
	var proc := ScreenSampler.spawn_helper()
	if proc.is_empty():
		_check(false, "%s：助手起不来" % label)
		return
	var stdio: FileAccess = proc.stdio
	_check(stdio.get_line().strip_edges() == "ready", "%s：第一行不是 ready" % label)
	stdio.store_line(JSON.stringify(request))
	stdio.flush()
	var deadline := Time.get_ticks_msec() + EXIT_WAIT_MS
	while OS.is_process_running(proc.pid) and Time.get_ticks_msec() < deadline:
		OS.delay_msec(20)
	var exited := not OS.is_process_running(proc.pid)
	var code := OS.get_process_exit_code(proc.pid)
	if not exited:
		OS.kill(proc.pid)
	_check(exited and code != 0, "%s：要非零退出：%s" % [label, str(code) if exited else "%d 毫秒还没退出" % EXIT_WAIT_MS])
	var rest := stdio.get_line().strip_edges()
	_check(rest == "", "%s：stdout 上不该有回包：%s" % [label, rest.left(40)])


func _check(cond: bool, what: String) -> void:
	if not cond:
		_ok = false
		printerr("失败：" + what)


func _rect(a: Array) -> Rect2i:
	return Rect2i(roundi(a[0]), roundi(a[1]), roundi(a[2]), roundi(a[3]))


func _ask(stdio: FileAccess, screen: Array, blocklist: Array) -> Dictionary:
	stdio.store_line(JSON.stringify({"screen": screen, "blocklist": blocklist}))
	stdio.flush()
	var reply = JSON.parse_string(stdio.get_line())
	_check(reply is Dictionary, "回包不是一行 JSON")
	return reply if reply is Dictionary else {}


## 回包只有那几样、类型对；每个窗口只有 rect 和 listed，rect 是整数、有面积、在要的那块里
func _check_reply(reply: Dictionary, screen: Array, label: String) -> void:
	_check(not reply.has("error"), "%s：助手这次没取成：%s" % [label, reply.get("error")])
	var keys := reply.keys()
	keys.sort()
	_check(keys == REPLY_KEYS, "%s：回包的键不对：%s" % [label, keys])
	_check(reply.get("front") in ScreenSampler.FRONTS, "%s：front 不是 clear / listed / unknown：%s" % [label, reply.get("front")])
	var windows = reply.get("windows")
	_check(windows is Array, "%s：windows 不是列表" % label)
	if not windows is Array:
		return
	var bounds := _rect(screen)
	for w in windows:
		var fields: bool = w is Dictionary and w.get("listed") is bool and w.get("rect") is Array and w.rect.size() == 4
		_check(fields, "%s：一个窗口的字段不全" % label)
		if not fields:
			continue
		var wk: Array = w.keys()
		wk.sort()
		_check(wk == WINDOW_KEYS, "%s：窗口只该有 rect 和 listed：%s" % [label, wk])
		var whole := true
		for v in w.rect:
			whole = whole and is_equal_approx(float(v), roundf(float(v)))
		var rect := _rect(w.rect)
		_check(whole and rect.has_area() and bounds.encloses(rect), "%s：rect 不是整数或不在要的那块里：%s" % [label, w.rect])
