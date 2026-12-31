extends Node2D
## 形象只认识素材清单和参数时间线，不判断她想做什么。
const BASE := "res://assets/characters/placeholder/"
const Placeholder := preload("res://placeholder.gd")
const INWARD := {"peek_left": Vector2.RIGHT, "peek_right": Vector2.LEFT, "peek_top": Vector2.DOWN, "peek_bottom": Vector2.UP}
var manifest: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(BASE + "manifest.json"))
var timeline: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(BASE + "rig/motions.json"))
var clips: Dictionary = timeline.clips
var rigs := {}
var rig: Node2D
var held_until := 0.0
var c: Dictionary
var posture := ""
var state_name := "lean_idle_right"
var clip := ""
var elapsed := 0.0
var action_left := 0.0
var changed := 0.0
var asleep: bool:
	get: return state_name == "asleep"
var mouth := 0.0
var touched := ""
var area := Rect2()
var rig_rect := Rect2()
var actions: Dictionary
var action_postures: Dictionary
var defaults: Dictionary
var face := ""
var moves: Array = []
var figure := 1.0
var pose: Dictionary = {}
var previous: Dictionary = {}
var speaking := false
var face_left := 0.0
var touch_side := 0.0
var touch_eye := ""
var touch_amount := 0.0
var touch_head := false
var mouse := Vector2.ZERO
var drag_speed := 0.0
var sway := Node2D.new()
var swing := 0.0
var swing_speed := 0.0
var stretch := 0.0
var stretch_speed := 0.0
var lean := 0.0
var clock := 0.0
var focused := false
var attention := 0.0
var retreat := 0.0
var entrance: Tween

func setup(config: Dictionary) -> void:
	c = config
	add_child(sway)
	show_state("lean_idle_right")

func show_state(name: String, entering := false, concentrate := false) -> void:
	focused = concentrate
	if state_name == name and is_instance_valid(rig) and name.begins_with("peek_") and not entering:
		# 两档沿用同一条表情和动作时间线，换身体时不打断正在说的话。
		changed = Time.get_ticks_msec() / 1000.0
		_load_rig(name)
		return
	if asleep or name == "asleep":
		# 入睡和醒来不继承上一套模型的呼吸、说话和触碰参数。
		face = ""
		speaking = false
		touch_amount = 0
		pose.clear()
	if entrance:
		entrance.kill()
	retreat = 0.0
	attention = 0.0
	if entering and not held():
		retreat = 1.0
		entrance = create_tween()
		entrance.tween_property(self, "retreat", 0.0, c.peek_slide).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		entrance.tween_callback(func(): stretch_speed = c.peek_arrive_kick)
	state_name = name
	held_until = 0
	var definition: Dictionary = manifest.states[name]
	actions = {}
	action_postures = {}
	action_left = 0
	moves.clear()
	sway.transform = Transform2D.IDENTITY
	swing = 0
	swing_speed = 0
	stretch = 0
	stretch_speed = c.hold_kick if held() else 0.0
	changed = Time.get_ticks_msec() / 1000.0
	if asleep:
		_play(definition.live.clip, definition.posture)
		return
	var layers := ["peek_left", "lean_idle_left"]
	if name.begins_with("lean_phone"):
		layers.append("lean_phone_left")
	layers.append(name)
	for layer in layers:
		var source: Dictionary = manifest.states[layer]
		actions.merge(source.live.actions, true)
		for action in source.live.actions:
			action_postures[action] = source.get("posture", "")
	_play(definition.live.clip, definition.get("posture", ""))
	if not held() and not asleep:
		_prepare.call_deferred("held_phone" if name.begins_with("lean_phone") else "held")

## 姿势定下来了，没在做动作，也没被摸着
func steady() -> bool:
	return action_left <= 0 and touched.is_empty() and Time.get_ticks_msec() / 1000.0 > changed + c.steady_seconds

# 当前姿势、拎起和最近落点共用有限缓存，未显示的模型不逐帧计算。
func _prepare(name: String) -> void:
	var definition: Dictionary = manifest if name == "" else manifest.postures[name]
	if not rigs.has(name):
		var model := Placeholder.new()
		model.hide()
		model.process_mode = Node.PROCESS_MODE_DISABLED
		sway.add_child(model)
		var state: Dictionary = manifest.states.get(name, {})
		var touch: Dictionary = definition.get("touch", state.get("touch", {}))
		var parameters := {}
		for motion in ([state.live.clip] if name == "asleep" else clips.keys()):
			parameters.merge(clips[motion].curves)
		model.setup(definition.rig_rect, touch.get("head", []), parameters.keys())
		var base := {}
		for parameter in model.get_parameter_ids():
			base[parameter] = model.get_parameter(parameter)
		rigs[name] = [model, base]
	else:
		var recent: Array = rigs[name]
		rigs.erase(name)
		rigs[name] = recent
	if rigs.size() > c.rig_cache:
		for old in rigs.keys():
			if old != posture:
				rigs[old][0].queue_free()
				rigs.erase(old)
				break

func _load_rig(name: String) -> void:
	if focused and name == state_name:
		name = manifest.states[name].get("focus", name)
	if posture == name and is_instance_valid(rig):
		return
	posture = name
	if is_instance_valid(rig):
		rig.hide()
		rig.process_mode = Node.PROCESS_MODE_DISABLED
	var definition: Dictionary = manifest if name == "" else manifest.postures[name]
	_prepare(name)
	rig = rigs[name][0]
	defaults = rigs[name][1]
	rig.process_mode = Node.PROCESS_MODE_INHERIT
	rig.show()
	var r: Array = definition.rig_rect
	rig_rect = Rect2(r[0], r[1], r[2], r[3])
	resize(figure)

func resize(amount: float) -> void:
	figure = amount
	var factor: float = c.avatar_height * figure / rig_rect.size.y
	if asleep:
		factor = c.avatar_height * figure * manifest.states.asleep.width_per_height / rig_rect.size.x
	rig.scale = Vector2.ONE * factor
	rig.position = -rig_rect.position * factor
	area = Rect2(Vector2.ZERO, rig_rect.size * factor)

func say(expression: String, gestures: Array, seconds := 0.0) -> void:
	if asleep:
		return
	if state_name.begins_with("peek_") and not speaking:
		stretch_speed = c.peek_talk_kick
	face = expression
	speaking = true
	face_left = c.face_seconds
	if held() or Time.get_ticks_msec() / 1000.0 < held_until:
		return
	moves = gestures.duplicate()
	_next()
	if seconds > 0:
		held_until = Time.get_ticks_msec() / 1000.0 + seconds
		action_left = maxf(action_left, seconds)

func finish_speaking() -> void:
	speaking = false

func held() -> bool:
	return state_name.begins_with("held")

func grip() -> Vector2:
	var point: Array = manifest.states[state_name].grip
	var canvas: Array = timeline.canvas
	return Vector2(point[0] / canvas[0], point[1] / canvas[1]) * area.size

func content_rect() -> Rect2:
	if asleep:
		return area
	var bounds: Array = _shape().bounds
	var canvas: Array = timeline.canvas
	var factor := area.size / Vector2(canvas[0], canvas[1])
	return sway.transform * Rect2(Vector2(bounds[0], bounds[1]) * factor, Vector2(bounds[2], bounds[3]) * factor)

func _play(name: String, body: String) -> void:
	previous = pose.duplicate()
	previous.erase("ParamPeek")  # 不在两条屏边的锚点间插值。
	_load_rig(body)
	clip = name
	elapsed = 0

func _next() -> void:
	changed = Time.get_ticks_msec() / 1000.0
	if moves.is_empty():
		var expression := "平常" if face.is_empty() else face
		var own: Dictionary = manifest.states[state_name].live.actions
		var response: String = own.get(expression, own.get("平常", manifest.states[state_name].live.clip)) if speaking and not held() else manifest.states[state_name].live.clip
		_play(response, clips[response].get("posture", manifest.states[state_name].get("posture", "")))
		action_left = 0
		return
	var move: String = moves.pop_front()
	var next: String = actions[move]
	_play(next, clips[next].get("posture", action_postures[move]))
	action_left = clips[clip].seconds

func hear() -> void:
	if asleep or held() or action_left > 0:
		return
	moves = ["抬头"]
	_next()

func _shape() -> Dictionary:
	return manifest.postures[posture] if posture.begins_with("focus_") else manifest.states[state_name]

func touch_at(point: Vector2) -> void:
	if asleep:
		return
	var zones: Dictionary = _shape().touch
	var local := rig.to_local(point)
	touch_side = clampf((local.x - zones.head[0]) / zones.head[2], -1, 1)
	touch_head = touched == "head"
	var right: bool = state_name.ends_with("_left") if state_name.begins_with("lean_") else local.x < zones.face[0]
	touch_eye = "" if touch_head else "ParamEyeROpen" if right else "ParamEyeLOpen"

func hit(point: Vector2) -> String:
	var definition := _shape()
	if not definition.has("touch"):
		return ""
	var local := rig.to_local(point)
	for key in ["head", "face"]:
		var ellipse: Array = definition.touch[key]
		var delta := (local - Vector2(ellipse[0], ellipse[1])) / Vector2(ellipse[2], ellipse[3])
		if delta.length_squared() <= 1:
			return "head" if key == "head" else "cheek"
	return ""

func _process(delta: float) -> void:
	if clip.is_empty() or not visible:
		return
	elapsed += delta
	clock += delta
	face_left = maxf(0, face_left - delta)
	if not speaking and face_left == 0 and not face.is_empty():
		face = ""
		if action_left <= 0:
			_next()
	touch_amount = move_toward(touch_amount, 0.0 if touched.is_empty() else 1.0, delta / (c.touch_return if touched.is_empty() else c.touch_press))
	if action_left > 0:
		action_left -= delta
		if action_left <= 0:
			_next()
	var motion: Dictionary = clips[clip]
	var at := fmod(elapsed, float(motion.seconds))
	var values := defaults.duplicate()
	for parameter in motion.curves:
		var points: Array = motion.curves[parameter]
		var value: float = points[-1][1]
		for n in range(1, points.size()):
			if at <= points[n][0]:
				value = lerpf(points[n - 1][1], points[n][1], smoothstep(points[n - 1][0], points[n][0], at))
				break
		values[parameter] = value
	# 探头的锚点是素材清单给定的；不能沿用动作中切姿态的过渡量。
	var definition: Dictionary = manifest.states[state_name]
	if definition.has("peek"):
		values.ParamPeek = definition.peek
	# 专注时把视线收向屏幕，主动动作和触摸仍由原时间线控制。
	attention = move_toward(attention, 1.0 if focused and state_name.begins_with("peek_") else 0.0, delta / c.focus_shift)
	if attention > 0 and not speaking and action_left <= 0 and touched.is_empty():
		var direction: Vector2 = INWARD[state_name]
		var gaze: Vector2 = direction * float(c.focus_gaze)
		values.ParamEyeBallX = lerpf(values.ParamEyeBallX, gaze.x, attention)
		values.ParamEyeBallY = lerpf(values.ParamEyeBallY, -gaze.y, attention)
	var weight := smoothstep(0, c.pose_blend, elapsed)
	for parameter in previous:
		if parameter in values:
			values[parameter] = lerpf(previous[parameter], values[parameter], weight)
	# 双手抓点固定在各自屏边，不把左右两套骨盆支点相互插值。
	if posture.begins_with("focus_"):
		values.ParamPeek = manifest.postures[posture].peek
	if weight == 1:
		previous.clear()
	for parameter in c.faces[face]:
		if parameter in values and (not speaking or action_left > 0 or parameter not in motion.curves):
			values[parameter] = c.faces[face][parameter]
	var amount := touch_amount
	var turn := touch_side * amount * (0.55 if touch_head else -0.7)
	if "ParamAngleZ" in values:
		values.ParamAngleZ += turn * (12.0 if "ParamPeek" in values or state_name == "awake" else 1.0)
	elif "ParamNod" in values:
		values.ParamNod += turn
	if "ParamBlink" in values:
		values.ParamBlink = maxf(values.ParamBlink, amount)
	for parameter in ["ParamEyeLOpen", "ParamEyeROpen"]:
		if parameter in values and (touch_eye.is_empty() or touch_eye == parameter):
			values[parameter] *= 1 - amount
	if "ParamMouthOpenY" in values:
		values.ParamMouthOpenY = mouth
	for parameter in values:
		rig.set_parameter(parameter, values[parameter])
	pose = values
	_motion(minf(delta, 1.0 / c.fps))

func _motion(delta: float) -> void:
	var target := 0.0
	var pivot := area.get_center()
	var basis := Transform2D.IDENTITY
	if held():
		var want := clampf(drag_speed * c.swing_per_speed, -c.swing_max, c.swing_max)
		swing_speed += ((want - swing) * c.swing_stiff - swing_speed * c.swing_damp) * delta
		swing += swing_speed * delta
		pivot = grip()
	elif state_name.begins_with("peek_"):
		var inward: Vector2 = INWARD[state_name]
		var along := Vector2(absf(inward.y), absf(inward.x))
		pivot -= inward * absf(area.size.dot(inward)) / 2
		var offset := mouse - position - pivot
		var near := clampf(1 - offset.length() / c.near_distance, 0, 1)
		var side := clampf(offset.dot(along) / c.lean_reach, -1, 1) * near
		target = sin(clock * TAU / c.breath_seconds) * c.breath + near * c.near_stretch
		lean = lerpf(lean, side * c.near_lean, 1 - exp(-delta * c.lean_ease))
	else:
		sway.transform = Transform2D.IDENTITY
		return
	stretch_speed += ((target - stretch) * c.stretch_stiff - stretch_speed * c.stretch_damp) * delta
	stretch += stretch_speed * delta
	if held():
		basis = Transform2D(swing, Vector2.ZERO) * Transform2D(Vector2(1 - stretch * c.stretch_squash, 0), Vector2(0, 1 + stretch), Vector2.ZERO)
	else:
		var inward: Vector2 = INWARD[state_name]
		var along := Vector2(absf(inward.y), absf(inward.x))
		var outward := inward * (1 + stretch) + along * lean
		var side: Vector2 = along * (1 - stretch * c.stretch_squash)
		basis = Transform2D(outward * inward.x + side * along.x, outward * inward.y + side * along.y, Vector2.ZERO)
	sway.transform = Transform2D(basis.x, basis.y, pivot - basis.basis_xform(pivot))
	if attention > 0 and state_name in ["peek_top", "peek_bottom"]:
		sway.position += (pivot - area.get_center()) * 2 * attention * c.focus_inset
	if retreat > 0:
		sway.position += (pivot - area.get_center()) * 2 * retreat
