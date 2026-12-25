class_name P2LDriver
extends AvatarDriver
## psd2live 驱动：平时画 .p2lrt 绑定（P2LCharacter 节点，见 addons/p2l），自带待机摇晃、呼吸、眨眼和口型。
## 条目带 live 字段时用绑定播；只有 anim 的条目（pose、睡着这类绑定摆不出来的画面）临时切到内置的
## 帧动画驱动，播完切回。两边按 manifest 的 rig_rect 对齐：它是帧画布在绑定画布上对应的矩形，
## 绑定按它缩放平移，所以对外的画布尺寸、原点都和帧动画一致。live 的写法见 docs/素材规范.md。
## 一个姿势一个绑定（站着是默认的 rig，坐着等写在 postures 里）。同一时间只装着当前那一个：一个绑定的贴图要占
## 近百 MB 显存，换姿势时读进新的、放掉旧的（读一个约 0.3 秒，这一下画面停住）。
## 待机、活动、pose 条目用 posture 选姿势；小动作、反应、表情不换姿势，在当前绑定上做。

## 绑定自己做的待机行为：眨眼、呼吸、口型（不跟随鼠标）
const RIG_BEHAVIORS := 1 | 2 | 8
## 参数（歪头、抬头这类）每秒向目标值靠拢的比例
const PARAM_EASE_PER_SECOND := 8.0
## 回默认值时差这么多以内就算到了
const PARAM_SETTLE := 0.01
## 说话时嘴一开一合的角速度（弧度 / 秒）
const TALK_FLAP_SPEED := 14.0
## 抚摸时跟随鼠标，戳一下短暂后仰，之后自然回到当前待机。
const TOUCH_PRESS_SECONDS := 0.11
const TOUCH_RETURN_SECONDS := 0.32
const TOUCH_BLINK_SECONDS := 0.16
const TOUCH_RELAX_SECONDS := 0.22
const TOUCH_EYES := ["ParamEyeLOpen", "ParamEyeROpen"]
const TOUCH_ANGLES := ["ParamAngleY", "ParamAngleZ", "ParamBodyAngleZ"]
## 决定画面姿势的类别；小动作、反应不换姿势
const BASE_CATEGORIES := [CharacterPack.STATES, Protocol.CAT_POSE]

var _pack: CharacterPack
var _frames := FrameDriver.new()
## 套一层 CanvasGroup：整体半透明时各网格先合成再变淡，重叠处不会更深
var _group := CanvasGroup.new()
var _rig                   # 当前姿势的绑定（P2LCharacter，只装着这一个）；不写类型：没装扩展也要能编译
var _posture := ""         # 当前绑定的姿势
var _base_posture := ""    # 当前待机 / 活动 / pose 画面的姿势（不管是绑定还是帧）
var _expression_id := ""   # 当前表情，换姿势时带到新绑定上
var _using_frames := false
var _body_key := ""
var _defaults := {}        # 当前绑定：参数名 -> 加载时的默认值
var _targets := {}         # 参数名 -> 当前条目要的值
var _pose := {}            # 参数名 -> 正在接管的参数的当前值（含正在回默认值的）
var _finish_timer := Timer.new()
var _talk_left := 0.0
var _talk_phase := 0.0
var _zones := {}
var _idle_clip := ""
var _touch_left := 0.0
var _touch_angles := Vector3.ZERO
var _touch_want := Vector3.ZERO
var _blink_eye := ""
var _resting := false
var _relax := 0.0


func _ready() -> void:
	add_child(_frames)
	add_child(_group)
	_finish_timer.one_shot = true
	add_child(_finish_timer)
	_finish_timer.timeout.connect(func(): body_finished.emit())
	_frames.body_finished.connect(func():
		if _using_frames:
			body_finished.emit())


func load_pack(pack: CharacterPack) -> void:
	_pack = pack
	_frames.load_pack(pack)
	_switch_rig("")


## 读一个姿势的绑定，摆到帧画布上；读不到返回 null。
## turned：这个姿势的帧是把画转了 180 度放的（从屏幕上边探下来的那张是正着画、倒着放），绑定照正着的画做，这里整个转过去
func _load_rig(path: String, rig_rect: Rect2, turned: bool):
	if not ClassDB.class_exists("P2LCharacter"):
		push_error("[avatar] 没装 p2l 扩展（见 addons/p2l/README.md）")
		return null
	var rig = ClassDB.instantiate("P2LCharacter")
	rig.centered = false
	rig.behaviors = RIG_BEHAVIORS
	if not rig.load(_pack.dir + path):
		push_error("[avatar] 读不到绑定：%s" % (_pack.dir + path))
		rig.free()
		return null
	var canvas := canvas_size()
	var k := canvas.x / rig_rect.size.x
	rig.scale = Vector2.ONE * k
	rig.position = Vector2(-canvas.x / 2.0, -canvas.y) - rig_rect.position * k
	if turned:  # 绕帧画布的中心转半圈：帧画布的右下角落在原来左上角的位置上
		rig.rotation = PI
		rig.position = Vector2(canvas.x / 2.0, 0.0) + rig_rect.position * k
	return rig


## 换到另一个姿势的绑定：读进新的、接上当前表情，旧的放掉（显存跟着还回去）；新的读不到就留在当前姿势
func _switch_rig(posture: String) -> void:
	if _rig != null and posture == _posture:
		return
	if posture != "" and not _pack.postures.has(posture):
		push_warning("[avatar] 没有姿势 %s 的绑定，留在当前姿势" % posture)
		return
	var spec: Dictionary = _pack.postures[posture] if posture != "" else {"rig": _pack.rig, "rig_rect": _pack.rig_rect, "turned": false}
	var rig = _load_rig(spec["rig"], spec["rig_rect"], spec["turned"])
	if rig == null:
		return
	if _rig != null:
		_rig.queue_free()
	_pose.clear()
	_targets.clear()
	_posture = posture
	_rig = rig
	_defaults = {}
	for id in rig.get_parameter_ids():
		_defaults[id] = rig.get_parameter(id)
	_group.add_child(rig)
	rig.set_expression(_expression_id)


func canvas_size() -> Vector2:
	return _frames.canvas_size()


func look_key(category: String, name: String) -> String:
	var entry := _pack.entry(category, name)
	var live = entry.get("live")
	if not live is Dictionary:
		return "frames:" + str(entry.get("anim", ""))
	return "rig:" + _entry_posture(category, entry)


## 画面是静帧（睡着、占位的活动画面）时什么都不叠：叠上去会整个换掉画面和道具，换成别的姿势的绑定或帧。
## 画面是绑定时，绑定上的小动作在哪个姿势的绑定上都能做；只有帧的小动作按姿势比（站着的摆手帧只叠在站姿上）
func can_overlay(category: String, name: String) -> bool:
	if _using_frames or _rig == null:
		return false
	var entry := _pack.entry(category, name)
	if entry.get("live") is Dictionary:
		return true
	return str(entry.get("posture", "")) == _base_posture


func show_body(category: String, name: String) -> void:
	var entry := _pack.entry(category, name)
	var live = entry.get("live")
	_finish_timer.stop()
	if category != CharacterPack.STATES or category + "/" + name != _body_key:
		cancel_touch()
	if category in BASE_CATEGORIES:
		_base_posture = str(entry.get("posture", ""))
		_zones = entry.get("touch", {})
	if _rig == null or not live is Dictionary:
		_use_frames(true)
		_body_key = ""
		_frames.show_body(category, name)
		return
	_use_frames(false)
	_switch_rig(_entry_posture(category, entry))
	var key := category + "/" + name
	var looping := category == CharacterPack.STATES
	if key == _body_key and looping:
		return  # 同一个待机，不重来
	_body_key = key
	var clip := str(live.get("clip", ""))
	if looping:
		_idle_clip = clip
	if clip == "":
		_rig.stop()  # 动作片段会盖掉参数（待机片段本身就在摆头），只调参数的条目先停掉它
	elif not _rig.play(clip):
		push_warning("[avatar] 绑定里没有动作 %s" % clip)
	_targets.clear()
	for id in live.get("params", {}):
		if _defaults.has(id):
			_targets[id] = float(live["params"][id])
		else:
			push_warning("[avatar] 绑定里没有参数 %s" % id)
	var seconds := float(live.get("seconds", 0.0))
	if seconds > 0.0:
		_finish_timer.start(seconds)


func show_face(expression: String) -> void:
	_end_blink()
	_frames.show_face(expression)
	var live = _pack.entry(Protocol.CAT_EXPRESSION, expression).get("live")
	if live is Dictionary:
		_expression_id = str(live.get("expression", ""))
		if _rig != null and not _rig.set_expression(_expression_id):
			push_warning("[avatar] 绑定里没有表情 %s" % _expression_id)


func talk(seconds: float) -> void:
	_end_blink()
	_talk_left = maxf(_talk_left, seconds)


## 触区以未旋转的绑定画布为准。逆变换还原贴边歪头、缩放和上边倒挂。
func touch_zone(point: Vector2) -> String:
	if _using_frames or _zones.is_empty():
		return ""
	var at: Vector2 = _rig.to_local(point)
	for key in ["face", "head"]:
		var z: Array = _zones[key]
		if ((at - Vector2(z[0], z[1])) / Vector2(z[2], z[3])).length_squared() <= 1.0:
			return key
	return ""


## 抚摸跟着手歪头，轻戳往反方向弹。空闲时戳脸颊才会眨一下这侧的眼。
func touch(point: Vector2, pet: bool) -> void:
	var head: Array = _zones["head"]
	var x: float = _rig.to_local(point).x
	var side := clampf((x - float(head[0])) / float(head[2]), -1.0, 1.0)
	if _touch_left <= 0.0:
		_rig.stop()
	if not pet or _blink_eye != "":
		_end_blink()
	if _expression_id == "" and _talk_left <= 0.0 and not _resting:
		if pet:
			_resting = true
		elif touch_zone(point) == "face":
			# 左侧靠墙只露出角色右眼，右侧靠墙只露出左眼。
			var right_eye := _posture.ends_with("_left") if _posture.begins_with("lean_") else x < float(_zones["face"][0])
			_blink_eye = "ParamEyeROpen" if right_eye else "ParamEyeLOpen"
		if _resting or _blink_eye != "":
			_rig.behaviors = RIG_BEHAVIORS & ~1
	_touch_left = TOUCH_PRESS_SECONDS + TOUCH_RETURN_SECONDS
	_touch_want = Vector3(-12.0, side * 15.0, side * 3.0) if pet else Vector3(15.0, -side * 18.0, -side * 4.0)


func _touch_step(delta: float) -> void:
	if delta >= _touch_left:
		cancel_touch()
		return
	_touch_left -= delta
	if _resting:
		# 连续揉动才慢慢合眼，手一离开就随头部回正睁开。
		var closed := 1.0 if _touch_left > TOUCH_RETURN_SECONDS else 0.0
		_relax = move_toward(_relax, closed, delta / TOUCH_RELAX_SECONDS)
		for id in TOUCH_EYES:
			_rig.set_parameter(id, 1.0 - smoothstep(0.0, 1.0, _relax))
	elif _blink_eye != "":
		var t := (TOUCH_PRESS_SECONDS + TOUCH_RETURN_SECONDS - _touch_left) / TOUCH_BLINK_SECONDS
		if t >= 1.0:
			_end_blink()
		else:
			_rig.set_parameter(_blink_eye, 1.0 - sin(PI * t))
	var target := _touch_want if _touch_left > TOUCH_RETURN_SECONDS else Vector3.ZERO
	_touch_angles = _touch_angles.lerp(target, 1.0 - exp(-17.0 * delta))
	for i in TOUCH_ANGLES.size():
		_rig.set_parameter(TOUCH_ANGLES[i], _touch_angles[i])


func _end_blink() -> void:
	if _resting:
		for id in TOUCH_EYES:
			_rig.set_parameter(id, _defaults[id])
		_relax = 0.0
		_resting = false
		_rig.behaviors = RIG_BEHAVIORS
	elif _blink_eye != "":
		_rig.set_parameter(_blink_eye, _defaults[_blink_eye])
		_blink_eye = ""
		_rig.behaviors = RIG_BEHAVIORS


func cancel_touch() -> void:
	if _touch_left <= 0.0:
		return
	_end_blink()
	_touch_left = 0.0
	_touch_angles = Vector3.ZERO
	for id in TOUCH_ANGLES:
		_rig.set_parameter(id, _defaults[id])
	if _idle_clip != "":
		_rig.play(_idle_clip)


func _process(delta: float) -> void:
	if _using_frames or _rig == null:
		return
	_ease_params(delta)
	if _touch_left > 0.0:
		_touch_step(delta)
	if _talk_left > 0.0:
		_talk_left -= delta
		_talk_phase += delta * TALK_FLAP_SPEED
		_rig.lip_sync(0.5 - 0.5 * cos(_talk_phase) if _talk_left > 0.0 else 0.0)


## 条目改过的参数向目标靠拢；条目换掉后，被改过的参数靠拢回默认值，到了就不再接管
func _ease_params(delta: float) -> void:
	var w := minf(1.0, delta * PARAM_EASE_PER_SECOND)
	for id in _targets:
		if not _pose.has(id):
			_pose[id] = _defaults[id]
	for id in _pose.keys():
		var target: float = _targets.get(id, _defaults[id])
		var v := lerpf(_pose[id], target, w)
		if not _targets.has(id) and absf(v - target) < PARAM_SETTLE:
			v = target
			_pose.erase(id)
		else:
			_pose[id] = v
		_rig.set_parameter(id, v)


## 待机、活动、pose 由条目选姿势（没写是默认姿势）；小动作、反应在当前姿势上做
func _entry_posture(category: String, entry: Dictionary) -> String:
	if category in BASE_CATEGORIES:
		return str(entry.get("posture", ""))
	return _posture


func _use_frames(on: bool) -> void:
	_using_frames = on
	_frames.visible = on
	_group.visible = not on
