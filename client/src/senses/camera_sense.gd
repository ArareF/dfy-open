class_name CameraSense
extends Node
## 手机的摄像头（只管开相机、出预览、取一张）：开相机、把画面转成 RGB。
## 相机给的是亮度和色度两张图（或一张 RGB），经 SubViewport 里的着色器转成 RGB；预览和取样都从这个 SubViewport 拿，
## 他在预览里看到的就是她看到的。不碰连接、不定节奏：通话里画面那一路通着时，eye.gd 隔 CAMERA_CHECK_SECONDS 用 grab
## 取一张交给 Picker（src/senses/picker.gd），送不送由它定。

signal state_changed  # 相机开没开成变了（界面改说法、报他给什么）

enum State { OFF, STARTING, RUNNING, FAILED }

const SHADER := "res://src/senses/camera_feed.gdshader"
const PERMISSION := "android.permission.CAMERA"
const MODE_PARAM := &"mode"

var state := State.OFF
var why := ""  # FAILED 时的原因（给界面看）

var _feed: CameraFeed
var _view: SubViewport
var _rect: TextureRect
var _mat: ShaderMaterial
var _front := false
var _laid_turns := 0  # 画面现在是按转几个 90° 摆的
var _mount := 0  # 相机装在手机上的方向：屏幕没转时画面要转几个 90°（开起来时从相机报的方向和屏幕转的算出来）
var _activity: Object  # 安卓的 Activity（读屏幕转了多少用）；别的平台是 null
var _size := Vector2i.ZERO  # 相机这一档的宽高（转之前）
var _frames := 0
var _frame_ms := 0  # 上一帧是什么时候来的
var _started_ms := 0
var _busy := false  # 正在取一张（等这一帧画完）


func _ready() -> void:
	if Engine.has_singleton("AndroidRuntime"):
		_activity = Engine.get_singleton("AndroidRuntime").getActivity()
	CameraServer.camera_feeds_updated.connect(_pick)
	get_tree().on_request_permissions_result.connect(_on_permission)


## 预览用的画面（没开相机时是 null）
func texture() -> Texture2D:
	return _view.get_texture() if _view != null else null


## 开相机：front 用前摄。开成了 state 变 RUNNING，开不成 FAILED（why 是原因）
func start(front: bool) -> void:
	_release()  # 换前后摄时不经过"关了"：身体那边不用跟着停
	_front = front
	_started_ms = Time.get_ticks_msec()
	_set_state(State.STARTING)
	if OS.get_name() == "Android" and not PERMISSION in OS.get_granted_permissions():
		OS.request_permissions()  # 结果从 on_request_permissions_result 回来
		return
	_open()


func stop() -> void:
	_release()
	_set_state(State.OFF)


func _release() -> void:
	if _feed != null:
		_feed.frame_changed.disconnect(_on_frame)
		_feed.feed_is_active = false
		_feed = null
	if _view != null:
		_view.queue_free()
		_view = null
	_frames = 0


## 取一张现在的画面（等这一帧画完再读回来，转成 RGB、超过主图的像素上限就等比缩）交给 done(img)。
## 相机没开着、上一张还没取完就不取，返回 false
func grab(done: Callable) -> bool:
	if state != State.RUNNING or _busy or _view == null:
		return false
	_busy = true
	_grab(done)
	return true


func _grab(done: Callable) -> void:
	await RenderingServer.frame_post_draw
	_busy = false
	if state != State.RUNNING or _view == null:
		return
	done.call(fitted(_view.get_texture().get_image()))


func _on_permission(permission: String, granted: bool) -> void:
	if permission != PERMISSION or state != State.STARTING or _feed != null:
		return
	if granted:
		_open()
	else:
		_fail("没给相机权限")


func _open() -> void:
	_started_ms = Time.get_ticks_msec()  # 从这时起等相机报上来（前面可能等了他答权限）
	CameraServer.monitoring_feeds = true  # 之后相机一个个报上来（camera_feeds_updated），已经报过的现在就挑
	_pick()


## 挑要用的那个相机：先等朝向对的；过了 CAMERA_START_SECONDS 还没有就用有的（_process 里兜底）
func _pick(any := false) -> void:
	if state != State.STARTING or _feed != null:
		return
	var want := CameraFeed.FEED_FRONT if _front else CameraFeed.FEED_BACK
	for feed in CameraServer.feeds():
		if feed.get_position() == want or any:
			_use(feed)
			return


func _use(feed: CameraFeed) -> void:
	_feed = feed
	var best := -1
	var best_score := -1
	var formats := feed.formats
	for i in formats.size():
		var w := int(formats[i].get("width", 0))
		var h := int(formats[i].get("height", 0))
		if w <= 0 or h <= 0 or w * h > Protocol.MAIN_MAX_PIXELS:
			continue
		var score := absi(w * h - UiStyle.CAMERA_TARGET_SIZE.x * UiStyle.CAMERA_TARGET_SIZE.y)
		if best < 0 or score < best_score:
			best = i
			best_score = score
	_size = UiStyle.CAMERA_TARGET_SIZE
	print("[camera] %s 给的尺寸：%s" % [feed.get_name(), ", ".join(formats.map(func(f: Dictionary) -> String:
		return "%d×%d" % [int(f.get("width", 0)), int(f.get("height", 0))]))])
	if best >= 0:
		feed.set_format(best, {})
		_size = Vector2i(int(formats[best]["width"]), int(formats[best]["height"]))
	feed.frame_changed.connect(_on_frame)
	feed.feed_is_active = true
	_build()
	print("[camera] 用 %s，%d×%d" % [feed.get_name(), _size.x, _size.y])


func _on_frame() -> void:
	_frames += 1
	_frame_ms = Time.get_ticks_msec()


func _build() -> void:
	_view = SubViewport.new()
	_view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	add_child(_view)
	_rect = TextureRect.new()
	_rect.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	_rect.stretch_mode = TextureRect.STRETCH_SCALE
	var y := CameraTexture.new()
	y.camera_feed_id = _feed.get_id()
	y.which_feed = CameraServer.FEED_Y_IMAGE
	var cbcr := CameraTexture.new()
	cbcr.camera_feed_id = _feed.get_id()
	cbcr.which_feed = CameraServer.FEED_CBCR_IMAGE
	_rect.texture = y
	_mat = ShaderMaterial.new()
	_mat.shader = load(SHADER)
	_mat.set_shader_parameter(&"y_tex", y)
	_mat.set_shader_parameter(&"cbcr_tex", cbcr)
	_rect.material = _mat
	_view.add_child(_rect)
	_layout()


## 相机报的方向是几个 90°（feed_transform 的转角；竖屏下 试的那台前摄是 270°、后摄 90°，11-11 真机量的）
func _reported_turns() -> int:
	return roundi(_feed.feed_transform.get_rotation() / (PI / 2.0)) if _feed != null else 0


## 屏幕现在转了几个 90°（安卓的 Surface.ROTATION_*：0 竖着，1、3 是两种横着）；读不到（不在安卓上）是 -1
func _screen_turns() -> int:
	if _activity == null:
		return -1
	return int(_activity.getWindowManager().getDefaultDisplay().getRotation())


## 一共顺时针转几个 90°，再加上他手动调的。
## 屏幕跟着手机转以后（11-14），方向按屏幕转了多少自己算：相机装在手机上的方向（_mount）加屏幕转的，
## 前摄往一头加、后摄往另一头。不直接用相机报的：Godot 4.7.2 对前后摄用的是同一头（前摄横过来差 180°），
## 而且它变得比界面早，界面还没转过去画面先倒了（11-14 真机上碰到的）。读不到屏幕转了多少就照相机报的
func _total_turns() -> int:
	var screen := _screen_turns()
	if screen < 0:
		return posmod(_reported_turns(), 4)
	return posmod(_mount + (screen if _front else -screen), 4)


## 按转了几个 90° 摆：画面绕左上角顺时针转，再挪回视口里
func _layout() -> void:
	if _view == null:
		return
	var turns := _total_turns()
	var w := float(_size.x)
	var h := float(_size.y)
	_rect.size = Vector2(w, h)
	_rect.rotation = turns * PI / 2.0
	_rect.position = [Vector2.ZERO, Vector2(h, 0.0), Vector2(w, h), Vector2(0.0, w)][turns]
	_laid_turns = turns
	_view.size = _size if turns % 2 == 0 else Vector2i(_size.y, _size.x)


func _process(_delta: float) -> void:
	if state == State.STARTING:
		if _feed != null and _frames > 0:
			_mount = _reported_turns() + maxi(_screen_turns(), 0)  # 相机报的方向要开起来以后才准；它报的是装的方向减去屏幕转的
			_layout()
			print("[camera] 来画面了，相机报 %d 个 90°，屏幕转了 %d，装的方向 %d，一共转 %d 个 90°" % [_reported_turns(), _screen_turns(), posmod(_mount, 4), _total_turns()])
			_set_state(State.RUNNING)
		elif Time.get_ticks_msec() - _started_ms > UiStyle.CAMERA_START_SECONDS * 1000.0:
			if OS.get_name() == "Android" and not PERMISSION in OS.get_granted_permissions():
				return  # 还在等他答权限（答了从 _on_permission 接着走）
			if _feed == null:
				_pick(true)  # 朝向对的没等到：有哪个用哪个
			if _feed == null:
				_fail("没找到摄像头")
			elif Time.get_ticks_msec() - _started_ms > UiStyle.CAMERA_START_SECONDS * 2000.0:
				_fail("摄像头没来画面")
	if state != State.RUNNING:
		return
	if _total_turns() != _laid_turns:  # 屏幕跟着手机转了（11-14）
		print("[camera] 屏幕转了 %d（相机报 %d 个 90°），一共转 %d 个 90°" % [_screen_turns(), _reported_turns(), _total_turns()])
		_layout()
	_mat.set_shader_parameter(MODE_PARAM, _feed.get_datatype())
	var now := Time.get_ticks_msec()
	if now - _frame_ms > UiStyle.CAMERA_STALL_SECONDS * 1000.0:
		# 开着却不来画面了：应用缩成小窗时 Godot 自己把相机停了（feed_is_active 还是 true，11-14 真机上看到的），关了再开
		_frame_ms = now
		print("[camera] 画面停了，重新开")
		_feed.feed_is_active = false
		_feed.feed_is_active = true


## 读回来的画面转成 RGB、超过主图的像素上限就等比缩
static func fitted(img: Image) -> Image:
	img.convert(Image.FORMAT_RGB8)
	var pixels := img.get_width() * img.get_height()
	if pixels > Protocol.MAIN_MAX_PIXELS:
		var k := sqrt(float(Protocol.MAIN_MAX_PIXELS) / pixels)
		img.resize(int(img.get_width() * k), int(img.get_height() * k), Image.INTERPOLATE_BILINEAR)
	return img


func _fail(reason: String) -> void:
	why = reason
	push_warning("[camera] 开不成：%s" % reason)
	_release()
	_set_state(State.FAILED)


func _set_state(next: State) -> void:
	if next == state:
		return
	state = next
	state_changed.emit()
