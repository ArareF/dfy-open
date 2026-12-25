class_name ScreenSampler
extends Node
## 桌面画面那一路（三条线两头都开着才通）：通话里画面那一路通着时（Picker.wants_frames，app 管开关），
## 每 PEEK_CHECK_SECONDS 取一次她那块屏，交给 Picker（sampled），没拍成就说原因（refused）。
## 截屏开关（他那头"给屏幕"）、"我在"、不截名单看 ScreenSense 的；常驻起窗口清单助手（window_helper.ps1，在线程里读，
## 等 ready 不卡主线程）只为护隐私：每次把不截名单交给它，它回名单要查的那个窗口是不是名单程序的（front）、名单程序的窗口
## 和挡在它们上面的窗口在哪（不带名字、标题）。前台是名单里的程序时这一次不截（blocked）；名单程序不在前台时，它露在屏上的
## 东西都涂黑（通知、悬浮小窗、工具窗口也算）。
## 每一张都走同一条路：先取一份清单，隔 WINDOW_LIST_LEAD_SECONDS 再截，截完马上再取一份，名单程序的窗口哪一份里露着
## 都涂（截之前那份管截的时候还在播的最小化、关掉、还原的动画：这时清单已经是最后的样子，早一点的那份里它还露着；
## 截之后那份管截的那一刻之后才弹出来、挪开的）。截之前那份里前台就是名单程序的，这一次不截；两份得是同一块屏、
## 同一份名单取的，不然这一张不要。
## 窗口清单不送给身体。取的样只在内存里，涂好交给 Picker 就丢。助手卡住、退出、起不来时重起一次，再出事这次就照实回 failed。
## 算的部分拆成静态函数，tests/screen_sampler_test.gd 喂假的清单和图。

signal sampled(img: Image)  # 这一次取的整屏（已经涂黑名单程序露出来的那块）
signal refused(reason: String)  # 这一次没拍成：Protocol.REFUSED_*

const HELPER_RES := "res://src/senses/window_helper.ps1"
const FRONTS := ["clear", "listed", "unknown"]  # 助手回的 front 只有这几种

var sense: ScreenSense  # 截屏开关、"我在"、不截名单看它的
var screen := 0
var last_rect := Rect2i()  # 最近一次截的那块屏（桌面物理像素）：她框一块时按它换算到屏上

var _active := false
var _pid := -1
var _stdio: FileAccess
var _thread: Thread
var _gen := 0  # 第几个助手：停了又起时，旧助手线程迟到的回调不认
var _helper_ready := false
var _helper_dead := false
var _asking := false
var _spawned_ms := -1
var _asked_ms := -1  # 这次请求什么时候发的（看门狗）
var _asked_key := ""  # 这一张的清单是按哪块屏、哪份名单取的：之后对不上就不要这一张
var _stage := Stage.IDLE
var _before := {}  # 这一张截之前取的那份清单
var _grab_at := -1  # 等着截：到这时候（毫秒）截
var _held: Image  # 截好了、等截完取的那份清单回来才涂（只在内存里；没截是 null）
var _held_rect := Rect2i()
var _restarts := 0
var _timer := Timer.new()

enum Stage { IDLE, BEFORE, WAIT, AFTER }  # 这一张走到哪了：空着、在取截之前那份、等着截、截好了在取截之后那份


func _ready() -> void:
	_timer.wait_time = UiStyle.PEEK_CHECK_SECONDS
	_timer.timeout.connect(_tick)
	add_child(_timer)


func _exit_tree() -> void:
	_stop_helper()


## 开 / 关取样（app 按 Picker.wants_frames 和连着、没开隐私定）。开的时候马上取一次清单
func set_active(on: bool) -> void:
	if on == _active:
		return
	_active = on
	if on:
		_restarts = 0
		_start_helper()
		_timer.start()
	else:
		_timer.stop()
		_stop_helper()


func is_active() -> bool:
	return _active


func _screen_rect() -> Rect2i:
	return Rect2i(DisplayServer.screen_get_position(screen), DisplayServer.screen_get_size(screen))


## 这一次的清单是按什么取的：她在哪块屏、名单是什么。变了，之前的清单都不算数
func _key() -> String:
	return "%s|%s" % [_screen_rect(), "\n".join(sense.blocklist)]


## 每 PEEK_CHECK_SECONDS 起一张：先看开关、"我在"，再取截之前那份清单；还在走上一张的不起新的（看门狗看着助手）
func _tick() -> void:
	if not _active:
		return
	var now := Time.get_ticks_msec()
	if _helper_dead:
		refused.emit(refusal({}, sense.enabled, sense.presence))
	elif _helper_ready:
		if _asking and now - _asked_ms > UiStyle.WINDOW_HELPER_REPLY_SECONDS * 1000:
			_helper_trouble("卡住了（%d 秒没回包）" % UiStyle.WINDOW_HELPER_REPLY_SECONDS)
		elif _stage == Stage.IDLE:
			var reason := refusal({"windows": [], "front": "clear"}, sense.enabled, sense.presence)
			if reason != "":
				refused.emit(reason)  # 关着、没亮：这一张不用取清单
			else:
				_asked_key = _key()
				_stage = Stage.BEFORE
				_ask(now)
	elif now - _spawned_ms > UiStyle.WINDOW_HELPER_READY_SECONDS * 1000:
		_helper_trouble("起不来（%d 秒还没 ready）" % UiStyle.WINDOW_HELPER_READY_SECONDS)


func _process(_delta: float) -> void:
	if _stage == Stage.WAIT and Time.get_ticks_msec() >= _grab_at:
		_grab()


## 问一份清单（这一张的屏、名单）
func _ask(now: int) -> void:
	_asking = true
	_asked_ms = now
	var r := _screen_rect()
	_write(JSON.stringify({"screen": [r.position.x, r.position.y, r.size.x, r.size.y], "blocklist": Array(sense.blocklist)}))


## 等够了：截，截完马上取截之后那份。这中间她换了屏、改了名单、关了开关、熄了"我在"，这一张不要
func _grab() -> void:
	var reason := refusal({"windows": [], "front": "clear"}, sense.enabled, sense.presence)
	if reason == "" and _asked_key != _key():
		reason = Protocol.REFUSED_FAILED
	if reason != "":
		_drop(reason)
		return
	var img := ScreenSense.grab(screen)
	if img == null or img.is_empty():
		push_warning("[screen] 截屏失败")
		_drop(Protocol.REFUSED_FAILED)
		return
	_held = img
	_held_rect = _screen_rect()
	_stage = Stage.AFTER
	_ask(Time.get_ticks_msec())


## 这一张不要了：说原因，手上的清单、截好的图都丢掉，下一轮从头来
func _drop(reason: String) -> void:
	refused.emit(reason)
	_stage = Stage.IDLE
	_before = {}
	_held = null


## 清单回来了（空是助手这次没取成）。截之前那份：前台是名单程序、读不懂的这一张不截，不然隔一会儿截；
## 截之后那份：对照两份涂好交出去。问的时候和现在不是同一块屏、同一份名单的不算数
func _on_list(list: Dictionary) -> void:
	var reason := refusal(list, sense.enabled, sense.presence)
	if reason == "" and _asked_key != _key():
		reason = Protocol.REFUSED_FAILED
	if reason != "":
		_drop(reason)
		return
	if _stage == Stage.BEFORE:
		_before = list
		_stage = Stage.WAIT
		_grab_at = Time.get_ticks_msec() + int(UiStyle.WINDOW_LIST_LEAD_SECONDS * 1000.0)
		return
	if _stage != Stage.AFTER or _held == null:
		_drop(Protocol.REFUSED_FAILED)
		return
	var img := _held
	var before := _before
	_stage = Stage.IDLE
	_before = {}
	_held = null
	last_rect = _held_rect
	sampled.emit(mask_blocked(mask_blocked(img, _held_rect, parse_windows(before)), _held_rect, parse_windows(list)))


## 这一刻能不能截：空串是能，否则是没拍成的原因。list 是截完取的那份清单，空是助手没了、这次没取成，查不了名单
static func refusal(list: Dictionary, enabled: bool, presence: bool) -> String:
	if not enabled:
		return Protocol.REFUSED_OFF
	if not presence:
		return Protocol.REFUSED_ABSENT
	if not readable(list):
		return Protocol.REFUSED_FAILED  # 清单没有、认不出：不知道该涂哪，不能放行
	if list.front == "listed":
		return Protocol.REFUSED_BLOCKED
	if list.front != "clear":
		return Protocol.REFUSED_FAILED  # 找不到名单要查的那个窗口，不能放行
	return ""


## 清单读得懂：windows 是列表、每一条都认得出，front 是认得的那几种
static func readable(list: Dictionary) -> bool:
	if not list.get("windows") is Array or not list.get("front") in FRONTS:
		return false
	return parse_windows(list).size() == list.windows.size()


## 助手清单里的窗口（叠放顺序从上到下），rect 转成整数的 Rect2i（JSON 读出来是浮点）。名单程序的标 blocked：
## listed 不是明明白白的 false 都当名单程序的（拿不准就涂）；rect 不是四个数的跳过（readable 已经让这种清单不截）
static func parse_windows(list: Dictionary) -> Array:
	var out := []
	for w in list.get("windows", []):
		if not w is Dictionary or not w.get("rect") is Array or w.rect.size() != 4:
			continue
		var r: Array = w.rect
		if not r.all(func(v): return v is float or v is int):
			continue
		var listed = w.get("listed")
		out.append({"rect": Rect2i(roundi(r[0]), roundi(r[1]), roundi(r[2]), roundi(r[3])), "blocked": (not listed is bool) or listed})
	return out


## 名单程序的窗口（不在前台）露在整屏上的那块涂成 SCREEN_BLOCKED_FILL：它的 rect 减去清单里叠在它上面的别的程序的窗口
## （助手只列挡得住的）。没有要涂的原样返回；有就涂在一份拷贝上（不动传进来的图）。换算到图里时左上向下、右下向上取整，宁可多涂一点
static func mask_blocked(img: Image, screen_rect: Rect2i, all: Array) -> Image:
	var size := img.get_size()
	var o := screen_rect.position
	var s := screen_rect.size
	var out: Image = null
	for i in all.size():
		if not all[i].blocked:
			continue
		var pieces: Array = [all[i].rect.intersection(screen_rect)]
		for j in i:
			if all[j].blocked:
				continue  # 名单程序的叠在名单程序的上面：两个都涂，不用减
			var cut: Rect2i = all[j].rect
			var rest := []
			for p in pieces:
				rest.append_array(subtract(p, cut))
			pieces = rest
		for p: Rect2i in pieces:
			if not p.has_area():
				continue
			var a := Vector2i(floori(float(p.position.x - o.x) * size.x / s.x), floori(float(p.position.y - o.y) * size.y / s.y))
			var b := Vector2i(ceili(float(p.end.x - o.x) * size.x / s.x), ceili(float(p.end.y - o.y) * size.y / s.y))
			var r := Rect2i(a, b - a).intersection(Rect2i(Vector2i.ZERO, size))
			if not r.has_area():
				continue
			if out == null:
				out = img.duplicate() as Image
			out.fill_rect(r, UiStyle.SCREEN_BLOCKED_FILL)
	return img if out == null else out


## r 减去 cut 剩下的几块（最多四块：上、下、左、右），不相交时就是 [r]
static func subtract(r: Rect2i, cut: Rect2i) -> Array:
	var x := r.intersection(cut)
	if not x.has_area():
		return [r]
	var out := []
	if x.position.y > r.position.y:
		out.append(Rect2i(r.position.x, r.position.y, r.size.x, x.position.y - r.position.y))
	if x.end.y < r.end.y:
		out.append(Rect2i(r.position.x, x.end.y, r.size.x, r.end.y - x.end.y))
	if x.position.x > r.position.x:
		out.append(Rect2i(r.position.x, x.position.y, x.position.x - r.position.x, x.size.y))
	if x.end.x < r.end.x:
		out.append(Rect2i(x.end.x, x.position.y, r.end.x - x.end.x, x.size.y))
	return out


## 她框的一块（最近送去的那张主图上的百分比：左、上、右、下）换算到那块屏上（桌面物理像素）；不合规矩是空的
static func box_on_screen(box: Array, screen_rect: Rect2i) -> Rect2i:
	if box.size() != 4:
		return Rect2i()
	var v: Array[float] = []
	for x in box:
		if not (x is float or x is int):
			return Rect2i()
		v.append(clampf(float(x), 0.0, 100.0))
	if v[2] <= v[0] or v[3] <= v[1]:
		return Rect2i()
	var o := screen_rect.position
	var s := Vector2(screen_rect.size)
	var a := Vector2i(o.x + floori(s.x * v[0] / 100.0), o.y + floori(s.y * v[1] / 100.0))
	var b := Vector2i(o.x + ceili(s.x * v[2] / 100.0), o.y + ceili(s.y * v[3] / 100.0))
	return Rect2i(a, b - a)


# ---- 窗口清单助手 ----

## 起窗口清单助手（PowershellHelper 起，起来约 0.6 秒）；请求和回包见 window_helper.ps1 开头。起不来返回空字典
static func spawn_helper() -> Dictionary:
	return PowershellHelper.spawn(HELPER_RES, [str(OS.get_process_id())])


func _start_helper() -> void:
	_gen += 1
	_spawned_ms = Time.get_ticks_msec()
	if not _launch(_gen):
		push_error("[screen] 窗口清单助手起不来，这次通话看不了屏幕（回 failed），下次开再起")
		_helper_dead = true
		_tick.call_deferred()


func _launch(gen: int) -> bool:
	var proc := spawn_helper()
	if proc.is_empty():
		return false
	_pid = proc.pid
	_stdio = proc.stdio
	_thread = Thread.new()
	_thread.start(_read_loop.bind(proc.stdio, proc.get("stderr"), gen))
	return true


func _kill() -> void:
	if _pid != -1:
		OS.kill(_pid)
		_pid = -1
	if _thread != null:
		_thread.wait_to_finish()
		_thread = null
	_stdio = null


func _write(line: String) -> void:
	_stdio.store_line(line)
	_stdio.flush()


## 停掉助手：手上的清单、截好的图都不要了（下次开从头取）
func _stop_helper() -> void:
	_gen += 1
	_kill()
	_helper_ready = false
	_helper_dead = false
	_asking = false
	_stage = Stage.IDLE
	_before = {}
	_held = null


## 助手出事了：这次还没重起过就重起一次；再出事记 dead，之后每次取样都当截不成，下次开再起
func _helper_trouble(what: String) -> void:
	if _stage != Stage.IDLE:
		refused.emit(Protocol.REFUSED_FAILED)  # 这一张走到一半助手出事了：不要
	if _restarts < UiStyle.WINDOW_HELPER_RESTARTS:
		_restarts += 1
		push_warning("[screen] 窗口清单助手%s，重起一次" % what)
		_stop_helper()
		_start_helper()
		return
	push_error("[screen] 窗口清单助手%s，重起过了还是不行，这次看不了屏幕（回 failed）" % what)
	_stop_helper()
	_helper_dead = true


## 工作线程：读助手的 stdout，一行一行交回主线程；助手退出后读完它的 stderr
func _read_loop(stdio: FileAccess, stderr: FileAccess, gen: int) -> void:
	while stdio.is_open() and stdio.get_error() == OK:
		var line := stdio.get_line().strip_edges()
		if line == "ready":
			_on_helper_ready.call_deferred(gen)
		elif line.begins_with("{"):
			_on_line.call_deferred(gen, line)
	var err := ""
	while stderr != null and stderr.is_open() and stderr.get_error() == OK:
		err += stderr.get_line().strip_edges() + " "
	_on_helper_gone.call_deferred(gen, err)


func _on_helper_ready(gen: int) -> void:
	if gen != _gen or not _active:
		return
	_helper_ready = true
	_tick()  # 开的时候马上起一张


func _on_line(gen: int, line: String) -> void:
	if gen != _gen or not _active:
		return
	_asking = false
	var list = JSON.parse_string(line)
	if not list is Dictionary or not list.get("windows") is Array:
		push_warning("[screen] 助手回的不是窗口清单，这一次不截")
		list = {}
	elif list.has("error"):
		push_warning("[screen] 助手这一次没取成清单，这一次不截：%s" % str(list.error))
		list = {}
	_on_list(list)


func _on_helper_gone(gen: int, err: String) -> void:
	if gen != _gen or not _active:
		return
	_pid = -1
	_helper_trouble("退出了：%s" % err.strip_edges().left(300))
