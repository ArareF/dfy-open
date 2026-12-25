class_name ScreenRest
extends ColorRect
## 熄屏（11-14）：手机摆在那儿当她的眼睛、耳朵、嘴的时候，屏幕不用亮着。
## 应用留在前台（真锁屏她就看不到了），把屏幕这头能省的都省掉，能做到哪步算哪步，不认屏幕是什么、有没有 root：
## 盖一层纯黑（OLED 的黑像素不发光；应用本来就是全屏的，没有系统栏要藏）、帧率降下来、这个窗口的背光压到最低（LCD），
## 再试着把面板的电断掉（要 root，没有就跳过）。相机、麦克风、连接、她的语音都不受影响。
## 亮回来：点一下屏幕，或者按一个键。面板断了电的手机触摸也跟着断（真机上看到的），只能按键，比如音量键。
## 万一应用在面板断着电时没了：按电源键睡下再叫醒，系统自己把面板开回来（11-14 真机验过）。

signal changed(on: bool)

const SU := "su"
const PANEL_OFF := "cmd display power-off 0"  # 只断默认那块屏的面板，系统仍当它亮着
const PANEL_BACK := "cmd display power-reset 0"
const BACKLIGHT_FIELD := "screenBrightness"  # WindowManager.LayoutParams 的字段
const BACKLIGHT_SYSTEM := -1.0  # 还给系统管

var _on := false
var _activity: Object  # 安卓的 Activity；别的平台是 null，背光和面板都不碰
var _fps := 0
var _panel_off := false
var _round := 0  # 第几次熄屏：等着断面板的那一下只认自己这一次


func _ready() -> void:
	color = UiStyle.EYE_REST_COLOR
	set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	mouse_filter = Control.MOUSE_FILTER_STOP  # 熄着时手指都落在这一层上，不点到底下的按钮
	visible = false
	if Engine.has_singleton("AndroidRuntime"):
		_activity = Engine.get_singleton("AndroidRuntime").getActivity()


func is_on() -> bool:
	return _on


func enter() -> void:
	if _on:
		return
	_on = true
	visible = true
	_fps = Engine.max_fps
	Engine.max_fps = UiStyle.EYE_REST_FPS
	_backlight(UiStyle.EYE_REST_BACKLIGHT)
	_round += 1
	get_tree().create_timer(UiStyle.EYE_REST_PANEL_SECONDS).timeout.connect(_cut_panel.bind(_round))
	changed.emit(true)


## 断面板的电。要等背光降到底以后：背光是系统一点点降下去的，它每调一次亮度都会顺手把面板重新点亮
## （11-14 真机上看到的：断电 0.3 秒后又亮了）。背光钉在最低以后系统不再调亮度，面板才一直关着
func _cut_panel(which: int) -> void:
	if _on and which == _round:
		_panel_off = _panel(PANEL_OFF)


## 亮回来。返回刚才是不是熄着
func leave() -> bool:
	if not _on:
		return false
	_on = false
	if _panel_off:
		_panel(PANEL_BACK)
		_panel_off = false
	_backlight(BACKLIGHT_SYSTEM)
	Engine.max_fps = _fps
	visible = false
	changed.emit(false)
	return true


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		leave()
		accept_event()


## 按键也亮回来（返回键除外：它走 eye.gd 的 NOTIFICATION_WM_GO_BACK_REQUEST，那边先问这里）
func _input(event: InputEvent) -> void:
	if _on and event is InputEventKey and event.pressed and event.keycode != KEY_BACK:
		leave()
		get_viewport().set_input_as_handled()


## 这个窗口的背光。LayoutParams.screenBrightness 是个字段，GDScript 碰不到字段，绕 Java 的反射；改窗口属性要在界面线程上
func _backlight(value: float) -> void:
	if _activity == null:
		return
	var activity := _activity
	var work := func() -> void:
		var window: Object = activity.getWindow()
		var params: Object = window.getAttributes()
		params.getClass().getField(BACKLIGHT_FIELD).setFloat(params, value)
		window.setAttributes(params)
	_activity.runOnUiThread(JavaClassWrapper.create_sam_callback("java.lang.Runnable", work))
	var error := JavaClassWrapper.get_exception()
	if error != null:
		push_warning("[rest] 调不了背光：%s" % error)


## 断 / 还面板的电（要 root）。返回成没成；没有 su、没给权限都是没成，别的几样照样生效。
## 在主线程上等它跑完：断和还不能跑乱了顺序（乱了面板就一直黑着）
func _panel(command: String) -> bool:
	if _activity == null:
		return false
	var code := OS.execute(SU, ["-c", command])
	print("[rest] %s：%d" % [command, code])
	return code == 0
