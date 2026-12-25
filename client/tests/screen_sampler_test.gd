extends SceneTree
## 桌面画面那一路的检查（src/senses/screen_sampler.gd，不碰真屏幕、不起助手，喂假的窗口清单和图）：
## 这一刻能不能截（开关、"我在"、助手没了、清单认不出、名单要查的那个是名单程序的、找不到它）、清单怎么读、
## 名单程序露出来的东西涂黑（通知、工具窗口这类叠在别的窗口上面的也涂；挡在它上面的别的窗口不涂，原图不动）、
## 一张图对照截之前、截之后两份清单涂（哪一份里露着都涂；问的时候屏、名单和现在不一样的那份不算数）、
## 她框的一块换算到屏上。清单的样子照 window_helper.ps1：只有 rect 和 listed，名单程序的窗口一个不落，别的只列挡得住的；
## 名单要查的那个（前台，前台是桌宠自己时是它底下那个）由助手认，回 front。
## 跑法（在 client/ 里）：Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/screen_sampler_test.gd

const SCREEN := Rect2i(1600, 108, 640, 360)  # 假的一块屏：不在原点，换算要减左上角
const WIN_A := [1700.0, 158.0, 200.0, 150.0]  # 清单里的 rect（JSON 读出来是浮点），这块屏里是 (100, 50)
const WIN_B := [2000.0, 258.0, 200.0, 150.0]

var _failed := 0


func _init() -> void:
	_refusal()
	_parse()
	_mask()
	_mask_everything_it_shows()
	_two_lists()
	_box()
	print("screen_sampler_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _check(label: String, ok: bool) -> void:
	if not ok:
		_failed += 1
		printerr("失败：%s" % label)


func _list(windows: Array, front := "clear") -> Dictionary:
	return {"windows": windows, "front": front, "ms": 0.1}


## 清单里的一个窗口：listed 是名单程序的，不是就是挡在名单程序上面的别的窗口
func _win(rect: Array, listed := false) -> Dictionary:
	return {"rect": rect, "listed": listed}


func _white() -> Image:
	var img := Image.create(SCREEN.size.x, SCREEN.size.y, false, Image.FORMAT_RGB8)
	img.fill(Color.WHITE)
	return img


## 这块屏里的 (x, y) 涂黑了没有
func _black(img: Image, x: int, y: int) -> bool:
	return img.get_pixel(x, y) == UiStyle.SCREEN_BLOCKED_FILL


func _refusal() -> void:
	var ok := _list([_win(WIN_A, true)])
	_check("开着、亮着、要查的那个不是名单程序的：能截", ScreenSampler.refusal(ok, true, true) == "")
	_check("他关着开关：off", ScreenSampler.refusal(ok, false, true) == Protocol.REFUSED_OFF)
	_check("没亮\"我在\"：absent", ScreenSampler.refusal(ok, true, false) == Protocol.REFUSED_ABSENT)
	_check("助手没了、查不了名单：failed", ScreenSampler.refusal({}, true, true) == Protocol.REFUSED_FAILED)
	_check("要查的那个是名单程序的：blocked", ScreenSampler.refusal(_list([], "listed"), true, true) == Protocol.REFUSED_BLOCKED)
	_check("找不到要查的那个：不能放行", ScreenSampler.refusal(_list([], "unknown"), true, true) == Protocol.REFUSED_FAILED)
	_check("front 认不出：不能放行", ScreenSampler.refusal(_list([], "chrome"), true, true) == Protocol.REFUSED_FAILED)
	_check("没有 front：不能放行", ScreenSampler.refusal({"windows": []}, true, true) == Protocol.REFUSED_FAILED)
	var broken := _list([_win(WIN_A, true), {"rect": [1.0, 2.0], "listed": true}])
	_check("清单里有认不出的窗口：不知道该涂哪，不能放行", ScreenSampler.refusal(broken, true, true) == Protocol.REFUSED_FAILED)
	_check("清单不是列表：不能放行", ScreenSampler.refusal({"windows": "坏的", "front": "clear"}, true, true) == Protocol.REFUSED_FAILED)


func _parse() -> void:
	var raw := [_win(WIN_B, true), _win(WIN_A), {"rect": [1.0, 2.0]}, "不是窗口", {"rect": [1.0, "2", 3.0, 4.0]},
		{"rect": [10.0, 10.0, 5.0, 5.0], "listed": "是"}, {"rect": [20.0, 20.0, 5.0, 5.0]}]
	var all := ScreenSampler.parse_windows(_list(raw))
	_check("坏的条目跳过：%s" % [all], all.size() == 4)
	if all.size() == 4:
		_check("名单程序的标出来", all[0].blocked and not all[1].blocked)
		_check("rect 转成整数：%s" % [all[1].rect], all[1].rect == Rect2i(1700, 158, 200, 150))
		_check("listed 不是明明白白的 false 都当名单程序的（拿不准就涂）", all[2].blocked and all[3].blocked)


## 名单程序不在前台时，露在整屏上的那块涂黑；挡在它上面的窗口不涂，原图不动
func _mask() -> void:
	_check("不相交原样", ScreenSampler.subtract(Rect2i(0, 0, 10, 10), Rect2i(20, 20, 5, 5)) == [Rect2i(0, 0, 10, 10)])
	var parts := ScreenSampler.subtract(Rect2i(0, 0, 10, 10), Rect2i(3, 3, 4, 4))
	var area := 0
	for r: Rect2i in parts:
		area += r.get_area()
	_check("中间挖一块剩四块：%s" % [parts], parts.size() == 4 and area == 100 - 16)
	_check("整个盖住剩空", ScreenSampler.subtract(Rect2i(0, 0, 10, 10), Rect2i(-5, -5, 30, 30)).is_empty())
	# A 在最上面，S（名单程序的）在 A 下面；这块屏里 A 是 (100, 50, 200, 150)，S 是 (50, 42, 300, 200)
	var all := ScreenSampler.parse_windows(_list([_win(WIN_A), _win([1650.0, 150.0, 300.0, 200.0], true)]))
	var img := _white()
	var masked := ScreenSampler.mask_blocked(img, SCREEN, all)
	_check("原图不动", img.get_pixel(60, 45) == Color.WHITE)
	_check("S 露出来的地方涂黑", _black(masked, 60, 45))
	_check("A 盖着的地方不涂", masked.get_pixel(150, 100) == Color.WHITE)
	_check("S 外面不涂", masked.get_pixel(400, 300) == Color.WHITE)
	var half := Image.create(SCREEN.size.x / 2, SCREEN.size.y / 2, false, Image.FORMAT_RGB8)
	half.fill(Color.WHITE)
	var small := ScreenSampler.mask_blocked(half, SCREEN, all)
	_check("图比屏小时照比例涂", _black(small, 30, 22) and small.get_pixel(75, 50) == Color.WHITE)
	var none := ScreenSampler.parse_windows(_list([]))
	_check("名单程序没有窗口（助手回空清单）原样返回同一张", ScreenSampler.mask_blocked(img, SCREEN, none) == img)


## 名单程序露出来的东西都涂：它的通知、悬浮小窗、工具窗口叠在别的窗口上面也涂（清单的样子照助手：名单程序的一个不落）
func _mask_everything_it_shows() -> void:
	# 从上到下：名单程序的通知 T（右下角，这块屏里 (500, 280, 120, 60)，置顶不抢焦点、没有标题）、
	# 浏览器 P（几乎整块屏，(20, 20, 600, 320)）、名单程序的工具窗口 W（(400, 40, 100, 80)，整个被 P 挡着）、
	# 名单程序的主窗口 M（(10, 10, 200, 150)，压在 P 下面）
	var list := _list([
		_win([2100.0, 388.0, 120.0, 60.0], true),
		_win([1620.0, 128.0, 600.0, 320.0]),
		_win([2000.0, 148.0, 100.0, 80.0], true),
		_win([1610.0, 118.0, 200.0, 150.0], true),
	])
	_check("名单程序的窗口一个不落也能截（前台不是它）", ScreenSampler.refusal(list, true, true) == "")
	var masked := ScreenSampler.mask_blocked(_white(), SCREEN, ScreenSampler.parse_windows(list))
	_check("通知盖在浏览器上面：涂黑", _black(masked, 560, 300))
	_check("浏览器露着的地方不涂", masked.get_pixel(300, 200) == Color.WHITE)
	_check("工具窗口被浏览器整个挡着：不涂", masked.get_pixel(420, 60) == Color.WHITE)
	_check("主窗口被浏览器挡着的地方不涂", masked.get_pixel(100, 100) == Color.WHITE)
	_check("主窗口露在浏览器外面的那条涂黑", _black(masked, 12, 12) and _black(masked, 100, 15))
	var on_top := _list([_win([2000.0, 148.0, 100.0, 80.0], true), _win([1620.0, 128.0, 600.0, 320.0])])
	var top := ScreenSampler.mask_blocked(_white(), SCREEN, ScreenSampler.parse_windows(on_top))
	_check("工具窗口叠在浏览器上面：整个涂黑", _black(top, 420, 60) and _black(top, 450, 100))
	var own := _list([_win([2100.0, 388.0, 120.0, 60.0], true), _win([1900.0, 300.0, 300.0, 150.0], true)])
	var stacked := ScreenSampler.mask_blocked(_white(), SCREEN, ScreenSampler.parse_windows(own))
	_check("名单程序自己的窗口叠在一起：上下两个都涂", _black(stacked, 560, 300) and _black(stacked, 310, 200))
	var off := _list([_win([2200.0, 400.0, 200.0, 200.0], true)])  # 一半伸到这块屏外面
	var edge := ScreenSampler.mask_blocked(_white(), SCREEN, ScreenSampler.parse_windows(off))
	_check("伸到屏外的只涂屏里那块", _black(edge, 620, 330) and edge.get_pixel(580, 330) == Color.WHITE)


## 一张图对照截之前（截前 WINDOW_LIST_LEAD_SECONDS 取的）、截之后（截完马上取的）两份清单涂：名单程序的窗口哪一份里露着都涂
func _two_lists() -> void:
	var qq := [1610.0, 118.0, 200.0, 150.0]  # 名单程序的窗口，这块屏里 (10, 10, 200, 150)
	var browser := [1600.0, 108.0, 640.0, 360.0]  # 整块屏那么大的浏览器
	var bare := _list([_win(qq, true)])  # 名单窗口露着
	var covered := _list([_win(browser), _win(qq, true)])  # 浏览器整个盖住它
	var gone := _list([])  # 名单窗口不见了（最小化、关掉了）
	var s := _sampler()
	var out := _run(s, bare, covered)
	_check("截之前它还露着、截完浏览器已经盖上（还原的动画还在播）：照样涂", out.img != null and _black(out.img, 100, 100))
	out = _run(s, bare, gone)
	_check("截完它已经没了、截之前还露着（最小化的动画还在播）：照样涂", out.img != null and _black(out.img, 100, 100))
	out = _run(s, covered, bare)
	_check("截之前被盖着、截完露出来（截的那一刻之后挪开的）：涂", out.img != null and _black(out.img, 100, 100))
	out = _run(s, covered, covered)
	_check("两份里都被盖着：不涂", out.img != null and out.img.get_pixel(100, 100) == Color.WHITE)
	_check("交出去以后从头来，手上什么都不留", s._stage == ScreenSampler.Stage.IDLE and s._before.is_empty() and s._held == null)
	out = _run(s, _list([], "listed"), covered)
	_check("截之前名单程序在前台：blocked，这一张不截", out.img == null and out.refused == Protocol.REFUSED_BLOCKED
		and not out.waited)
	out = _run(s, bare, _list([], "listed"))
	_check("截完名单程序到了前台：blocked，不交图", out.img == null and out.refused == Protocol.REFUSED_BLOCKED)
	out = _run(s, bare, {})
	_check("截完没取成清单：failed，不交图", out.img == null and out.refused == Protocol.REFUSED_FAILED)
	out = _run(s, {}, covered)
	_check("截之前没取成清单：failed，不截", out.img == null and out.refused == Protocol.REFUSED_FAILED and not out.waited)
	out = _run(s, bare, covered, false)
	_check("问的时候屏、名单和现在不一样：不交图", out.img == null and out.refused == Protocol.REFUSED_FAILED)
	s.sense.presence = false
	out = _run(s, covered, covered)
	_check("截之前那份回来时他走开了：absent，不截", out.img == null and out.refused == Protocol.REFUSED_ABSENT and not out.waited)
	s.free()


## 一个不起助手的 ScreenSampler：开关开着、亮着"我在"
func _sampler() -> ScreenSampler:
	var s := ScreenSampler.new()
	s.sense = ScreenSense.new()
	s.sense.enabled = true
	s.sense.presence = true
	return s


## 走一张：截之前那份清单回来是 before；等够了就假装截了一张白图（不碰真屏幕），截之后那份回来是 after。
## 交出来的图、没拍成的原因、截之前那份回来后等没等着截
func _run(s: ScreenSampler, before: Dictionary, after: Dictionary, same_key := true) -> Dictionary:
	var got := {"img": null, "refused": "", "waited": false}
	var on_img := func(img: Image) -> void: got.img = img
	var on_refused := func(reason: String) -> void: got.refused = reason
	s.sampled.connect(on_img)
	s.refused.connect(on_refused)
	s._asked_key = s._key()
	s._stage = ScreenSampler.Stage.BEFORE
	s._on_list(before)
	got.waited = s._stage == ScreenSampler.Stage.WAIT
	if got.waited:
		if not same_key:
			s._asked_key = "问的时候在别的屏上、名单还是旧的"
		s._held = _white()
		s._held_rect = SCREEN
		s._stage = ScreenSampler.Stage.AFTER
		s._on_list(after)
	s.sampled.disconnect(on_img)
	s.refused.disconnect(on_refused)
	return got


## 她框的一块：左、上、右、下是主图宽高的百分之几，换算到那块屏（桌面物理像素）
func _box() -> void:
	var r := ScreenSampler.box_on_screen([25, 50, 75, 100], SCREEN)
	_check("百分比换算到屏上：%s" % r, r == Rect2i(1760, 288, 320, 180))
	var f := ScreenSampler.box_on_screen([12.5, 40.0, 38.0, 52.0], SCREEN)
	_check("带小数的照样换：%s" % f, f.position.x >= 1680 and f.end.x <= 1844 and f.has_area())
	_check("超出 0～100 的裁进来", ScreenSampler.box_on_screen([-10, -10, 200, 200], SCREEN) == SCREEN)
	_check("左右反了是空的", not ScreenSampler.box_on_screen([60, 10, 40, 20], SCREEN).has_area())
	_check("不是四个数是空的", not ScreenSampler.box_on_screen([1, 2, 3], SCREEN).has_area())
	_check("有不是数的是空的", not ScreenSampler.box_on_screen([1, "2", 3, 4], SCREEN).has_area())
	_check("还没截过（空屏）是空的", not ScreenSampler.box_on_screen([10, 10, 20, 20], Rect2i()).has_area())
