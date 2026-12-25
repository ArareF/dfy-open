class_name Avatar
extends Node2D
## 形象状态：醒着 / 睡着 / 断开、当前活动、说话时的表情和小动作、限时的 pose / reaction。
## 把身体的指令翻译成"现在该播什么"，只调驱动接口。
## 原点是脚底中点。
## 场景：待机、活动、pose 条目可以带前后景道具图（scene），画在驱动的后面 / 前面，图的中心对齐画布中心；
## 道具图可以比画布大（腿边的茶盘、伸到脚下的坐垫）。Windows 上鼠标穿透区域以外的像素不画，
## 所以 app 要把 prop_rects() 也包进穿透区域；点到道具也算点到她。
## 过场：换待机或 pose 时，驱动的画面键（look_key）或道具变了，就淡出 → 进度条 → 淡入；
## 小动作和反应是说话、当面那一下，不走过场，直接在当前画面上做。

## 场景道具换了，或者她的画面换了、有像素的范围跟着变了（app 要重新布局）
signal scene_changed

## 最后一条气泡之后，表情保持多久再回平常
const TALK_HOLD_SECONDS := 6.0
## pose 没给秒数或给了非正数时的兜底时长
const POSE_FALLBACK_SECONDS := 3.0
## 说话时嘴动多久：按气泡字数估，每字这么多秒，再夹在上下限之间
const TALK_SECONDS_PER_CHAR := 0.12
const TALK_MIN_SECONDS := 0.6
const TALK_MAX_SECONDS := 6.0

var _pack: CharacterPack
var _driver: AvatarDriver
var _stage := Node2D.new()          # 道具 + 驱动，整体缩放到显示高度、过场时整体淡出淡入
var _back := Sprite2D.new()
var _front := Sprite2D.new()
var _loader := TransitionLoader.new()
var _shown_key := "-"               # 当前画面的键（驱动画面键 + 道具）；"-" 表示还没画过，第一次直接切
var _pending := []                  # 过场中等着换上的 [类别, 名字]
var _transition: Tween
var _swapped := true                # 当前过场是否已经换过画面（在淡入段）
var _pose_active := false           # pose / reaction 正在摆（含过场中）；到点前不回待机
var _pose_seconds := 0.0
var _used_rects := {}               # 道具贴图 -> 图里有像素的范围（像素坐标），每张图只算一次
var _anim_rects := {}               # 帧动画文件夹 -> 各帧有像素的范围合起来（画布像素），每个文件夹只算一次
var _content := Rect2()             # 当前画面里她有像素的范围（画布像素）；没算出来是空的
var _online := false
var _motion_playing := false
var _sway := Node2D.new()           # 程序让她动的那一层（_process 里算）：探头时一伸一缩、歪过去，被拎着时晃；_stage 在它里面
var _edge := ""  # 贴着屏幕哪条边探头（CharacterPack.EDGES 之一，主场景照她的位置定）；包里没有探头的画面就用不上
var _seeing := true  # 他的屏幕这会儿在不在给她看；不在看时贴着左右边的她靠着墙
var _scene := ""     # 身体发的 scene（她在做哪类事），靠墙时照它挑哪张
var _hide := 0.0          # 探头时整个往边后面缩了多少（逻辑像素）；0 是全探出来
var _hide_tween: Tween
var _stretch := 0.0       # 这会儿往外伸了多少（比例，负的是缩回去），弹簧一样跟着该有的值走
var _stretch_speed := 0.0
var _lean := 0.0          # 顺着边歪了多少（比例）
var _mouse := Vector2.INF  # 鼠标在哪（父节点坐标）；INF 是没人告诉过
var _clock := 0.0
var _next_idle := 0.0     # 下一次自己动一下是什么时候（_clock）
var _held := false   # 他按着她拖：被拎起来的样子，绕着拎着的那一点晃
var _swing := 0.0    # 这会儿摆到多少弧度
var _swing_speed := 0.0
var _last_x := 0.0   # 上一帧在哪（横向），算拖得多快
var _pose_timer := Timer.new()
var _talk_timer := Timer.new()
var _base_scale := 1.0   # 帧画布到屏幕的缩放（set_display_height 定）
var _shown_scale := 1.0  # 当前画面自己的缩放（条目的 scale）


func setup(pack: CharacterPack, display_height: float) -> void:
	_pack = pack
	match pack.driver:
		CharacterPack.DRIVER_P2L:
			_driver = P2LDriver.new()
		CharacterPack.DRIVER_FRAME:
			_driver = FrameDriver.new()
		_:
			push_error("[avatar] 不支持的驱动：%s，按 frame 处理" % pack.driver)
			_driver = FrameDriver.new()
	add_child(_sway)
	_sway.add_child(_stage)
	_stage.add_child(_back)
	_stage.add_child(_driver)
	_stage.add_child(_front)
	_driver.load_pack(pack)
	var canvas := _driver.canvas_size()
	for sprite in [_back, _front]:
		sprite.position = Vector2(0.0, -canvas.y / 2.0)
	set_display_height(display_height)
	_loader.modulate.a = 0.0
	add_child(_loader)
	_driver.body_finished.connect(_on_body_finished)
	for t in [_pose_timer, _talk_timer]:
		t.one_shot = true
		add_child(t)
	_pose_timer.timeout.connect(func():
		_pose_active = false
		_refresh_body())
	_talk_timer.timeout.connect(func(): _driver.show_face(Protocol.EXPRESSION_DEFAULT))
	_driver.show_face(Protocol.EXPRESSION_DEFAULT)
	_refresh_body()


## 帧画布画多高（逻辑像素）：形象整体的大小，设置里的"形象大小"乘在这上面。各画面在这之上再乘自己的 scale（见 _picture_scale）
func set_display_height(height: float) -> void:
	var canvas := _driver.canvas_size()
	if canvas.y > 0:
		_base_scale = height / canvas.y
	_stage.scale = Vector2.ONE * _base_scale * _shown_scale
	_loader.position = Vector2(0.0, -height / 2.0)
	scene_changed.emit()


## 这张画面自己的缩放（形象包条目的 scale，省略是 1）：各张画里她画得不一样大，靠它把头对成一样大
func _picture_scale(category: String, name: String) -> float:
	return float(_pack.entry(category, name).get("scale", 1.0))


## 屏幕上的外框（父节点坐标）
func display_rect() -> Rect2:
	var size := _driver.canvas_size() * _stage.scale
	return Rect2(position.x - size.x / 2.0, position.y - size.y, size.x, size.y)


## 她实际有像素的范围（父节点坐标），不含画布的透明边；按当前画面的帧算，绑定驱动的画面和帧对齐，一样用。
## 身旁的东西（聊天列）贴着它摆。没算出来就是外框
func content_rect() -> Rect2:
	var frame := display_rect()
	if not _content.has_area():
		return frame
	return Rect2(frame.position + _content.position * _stage.scale, _content.size * _stage.scale)


## 当前道具实际有像素的范围（父节点坐标），不含透明边；没有道具是空数组
func prop_rects() -> Array[Rect2]:
	var rects: Array[Rect2] = []
	for sprite in [_back, _front]:
		var tex: Texture2D = sprite.texture
		if tex == null:
			continue
		if not _used_rects.has(tex):
			_used_rects[tex] = tex.get_image().get_used_rect()
		var used: Rect2 = _used_rects[tex]
		var top_left: Vector2 = sprite.position - tex.get_size() / 2.0 + used.position
		rects.append(Rect2(position + top_left * _stage.scale, used.size * _stage.scale))
	return rects


func set_online(online: bool) -> void:
	_online = online
	if not online:
		_pose_active = false
		_pose_timer.stop()
		_talk_timer.stop()
		_motion_playing = false
		_driver.show_face(Protocol.EXPRESSION_DEFAULT)
	_refresh_body()


## 她说一段：换表情、做小动作、动嘴。seconds 是这段语音的真实长度（出声说的，嘴照它动）；没有就按字数估
func on_bubble(text: String, expression: String, motion: String, seconds := -1.0) -> void:
	if _peeking():  # 探头时说话：往外弹一下
		_stretch_speed += UiStyle.PEEK_TALK_KICK
	if seconds > 0.0:
		_driver.talk(seconds)
	elif text != "":
		_driver.talk(clampf(text.length() * TALK_SECONDS_PER_CHAR, TALK_MIN_SECONDS, TALK_MAX_SECONDS))
	if expression == "" or not _pack.has_entry(Protocol.CAT_EXPRESSION, expression):
		if expression != "":
			push_warning("[avatar] 身体用了没声明的表情：%s" % expression)
		expression = Protocol.EXPRESSION_DEFAULT
	_driver.show_face(expression)
	_talk_timer.start(maxf(TALK_HOLD_SECONDS, seconds))  # 表情至少留到这段说完
	if motion == "":
		return
	if not _pack.has_entry(Protocol.CAT_MOTION, motion):
		push_warning("[avatar] 身体用了没声明的小动作：%s" % motion)
		return
	# 正在摆 pose、过场中、或当前画面做不了（坐着的帧上不能站起来点头）时不做小动作，只换脸
	if not _held and not _pose_active and not _transitioning() and _driver.can_overlay(Protocol.CAT_MOTION, motion):
		_motion_playing = true
		_driver.show_body(Protocol.CAT_MOTION, motion)


## 这个包有没有被拎起来的画面：有的话他拖她时是这个样子
func can_hold() -> bool:
	return _pack.has_entry(CharacterPack.STATES, CharacterPack.STATE_HELD)


func held() -> bool:
	return _held


## 拎着的那一点相对脚底中点（position）在哪（父节点坐标）：主场景把这一点对到鼠标上
func grip() -> Vector2:
	var at: Array = _pack.entry(CharacterPack.STATES, CharacterPack.STATE_HELD).get("grip", [0, 0])
	return _canvas_rect(Rect2(at[0], at[1], 0.0, 0.0), _picture_scale(CharacterPack.STATES, CharacterPack.STATE_HELD)).position


## 拎起来 / 放下：画面当场换，不走淡出淡入的过场（抓的那一下要跟手）。拎起来那一下身体往下坠一坠
func set_held(on: bool) -> void:
	if on == _held or not can_hold():
		return
	_held = on
	if _hide_tween != null:
		_hide_tween.kill()
	_hide = 0.0
	_swing = 0.0
	_swing_speed = 0.0
	_last_x = position.x
	_stretch = 0.0
	_stretch_speed = UiStyle.HELD_GRAB_KICK if on else 0.0
	_sway.transform = Transform2D.IDENTITY
	if on:
		# 换成拎起会停掉旧的结束计时；同时释放身体，以免松手后还在等旧动作。
		_motion_playing = false
		_pose_active = false
		_pose_timer.stop()
		_show_now(CharacterPack.STATES, CharacterPack.STATE_HELD)
	else:
		_refresh_body()


## 当场换上这个画面，不走淡出、转圈、淡入的过场：拎起来、放下、贴到哪条边，这些是跟着手的，等不得
func _show_now(category: String, name: String) -> void:
	if _transition != null:
		_transition.kill()
	_stage.modulate.a = 1.0
	_loader.modulate.a = 0.0
	_pending = []
	_swapped = true
	_apply(category, name)


## 鼠标在哪（父节点坐标，主场景每帧给）：探头时它靠近了，她往外多伸一点、朝它歪过去
func set_mouse(at: Vector2) -> void:
	_mouse = at


func touch_zone(at: Vector2) -> String:
	if _held or not _online or _transitioning():
		return ""
	return _driver.touch_zone(to_global(at - position))


## 不抢身体正在做的动作；手还在摸的时候不要自行缩走。
func touch(at: Vector2, pet: bool) -> void:
	if _held or _pose_active or _motion_playing or _transitioning():
		return
	_next_idle = maxf(_next_idle, _clock + UiStyle.PEEK_IDLE_MIN_SECONDS)
	_driver.touch(to_global(at - position), pet)


func cancel_touch() -> void:
	_driver.cancel_touch()


## 程序让她动的那一层（_sway）每帧在这里算：被拎着时绕着拎着的那一点晃，探头时一伸一缩、歪过去、躲一下，别的时候不动
func _process(delta: float) -> void:
	delta = minf(delta, UiStyle.SWAY_MAX_STEP)  # 卡了一下的那一帧别把弹簧弹飞
	_clock += delta
	if _held:
		var speed := (position.x - _last_x) / maxf(delta, 0.001)
		_last_x = position.x
		var want := clampf(speed * UiStyle.HELD_SWING_PER_SPEED, -UiStyle.HELD_SWING_MAX, UiStyle.HELD_SWING_MAX)
		_swing_speed += ((want - _swing) * UiStyle.HELD_SWING_STIFF - _swing_speed * UiStyle.HELD_SWING_DAMP) * delta
		_swing += _swing_speed * delta
		_spring(delta, 0.0)
		# 绕着拎着的那一点：先往下坠（拉长、变窄），再转；那一点留在原处
		var hang := Transform2D(Vector2(1.0 - _stretch * UiStyle.STRETCH_SQUASH, 0.0), Vector2(0.0, 1.0 + _stretch), Vector2.ZERO)
		var turned := Transform2D(_swing, Vector2.ZERO) * hang
		var pivot := grip()
		_sway.transform = Transform2D(turned.x, turned.y, pivot - turned.basis_xform(pivot))
	elif _peeking():
		_sway.transform = _peek_sway(delta)
	else:
		_sway.transform = Transform2D.IDENTITY


## 这会儿画的是不是贴边探头的那张（摆着别的样子、靠着墙、断开时不是）
func _peeking() -> bool:
	return _online and _edge != "" and can_peek() and not _pose_active \
		and _edge_state(_edge) == CharacterPack.STATE_PEEK % _edge  # 小动作是叠在探头的画面上做的，还算探头


## 往外伸了多少（_stretch）像弹簧一样跟着 want 走：推它一下（_stretch_speed 加一点）就弹几下收住
func _spring(delta: float, want: float) -> void:
	_stretch_speed += ((want - _stretch) * UiStyle.STRETCH_STIFF - _stretch_speed * UiStyle.STRETCH_DAMP) * delta
	_stretch += _stretch_speed * delta


## 探头时怎么动。她是被屏幕边切住的，往里挪会露出切口，所以只做这几样，切口那条线一直留在屏幕边上：
## 顺着"往里"的方向伸长、缩短（呼吸、鼠标靠近、说话和刚到时弹一下），顺着边歪过去（朝着鼠标），整个往边后面缩（躲一下、刚到时滑出来）
func _peek_sway(delta: float) -> Transform2D:
	var rect := edge_rect(_edge)
	var inward: Vector2 = {"left": Vector2.RIGHT, "right": Vector2.LEFT, "top": Vector2.DOWN, "bottom": Vector2.UP}[_edge]
	var along := Vector2(absf(inward.y), absf(inward.x))  # 顺着边的方向（朝右或朝下）
	var depth := absf(rect.size.dot(inward))              # 探出来多深
	var pivot := rect.get_center() - inward * depth / 2.0  # 切口那条线的中点
	var near := 0.0
	var side := 0.0
	if _mouse.is_finite():
		var to := _mouse - (position + pivot)
		near = clampf(1.0 - to.length() / UiStyle.PEEK_NEAR_PIXELS, 0.0, 1.0)
		side = clampf(to.dot(along) / UiStyle.PEEK_LEAN_REACH, -1.0, 1.0) * near
	if _clock >= _next_idle:  # 隔一阵自己动一下：有时躲一下再探出来，有时只是伸一伸
		_next_idle = _clock + randf_range(UiStyle.PEEK_IDLE_MIN_SECONDS, UiStyle.PEEK_IDLE_MAX_SECONDS)
		if randf() < UiStyle.PEEK_DUCK_CHANCE:
			_duck(depth)
		else:
			_stretch_speed += UiStyle.PEEK_IDLE_KICK
	var breath := sin(_clock * TAU / UiStyle.PEEK_BREATH_SECONDS) * UiStyle.PEEK_BREATH
	_spring(delta, breath + near * UiStyle.PEEK_NEAR_STRETCH)
	_lean = lerpf(_lean, side * UiStyle.PEEK_NEAR_LEAN, 1.0 - exp(-delta * UiStyle.PEEK_LEAN_EASE))
	var grow := maxf(-0.5, _stretch)
	var out_axis := inward * (1.0 + grow) + along * _lean                # 往里走一步变成走这么多：伸长，再顺着边歪
	var side_axis := along * (1.0 - grow * UiStyle.STRETCH_SQUASH)       # 伸长时顺着边窄一点
	var x_axis := out_axis * inward.x + side_axis * along.x
	var y_axis := out_axis * inward.y + side_axis * along.y
	return Transform2D(x_axis, y_axis, pivot - (x_axis * pivot.x + y_axis * pivot.y) - inward * _hide)


## 躲一下：缩到边后面一截，停一停再探出来，探出来时弹一下
func _duck(depth: float) -> void:
	if _hide_tween != null and _hide_tween.is_running():
		return
	_hide_tween = create_tween()
	_hide_tween.tween_property(self, "_hide", depth * UiStyle.PEEK_DUCK_RATIO, UiStyle.PEEK_DUCK_SECONDS).set_trans(Tween.TRANS_SINE)
	_hide_tween.tween_interval(UiStyle.PEEK_DUCK_HOLD_SECONDS)
	_hide_tween.tween_property(self, "_hide", 0.0, UiStyle.PEEK_DUCK_SECONDS).set_trans(Tween.TRANS_SINE)
	_hide_tween.tween_callback(func() -> void: _stretch_speed += UiStyle.PEEK_IDLE_KICK)


## 这个包有没有贴边探头的画面（四条边各一张）：有的话她在这台就是这个样子
func can_peek() -> bool:
	return _pack.has_entry(CharacterPack.STATES, CharacterPack.STATE_PEEK % CharacterPack.EDGES[0])


## 贴着这条边时画的那张（探头或靠墙）里，她有像素的范围相对脚底中点（position）在哪（父节点坐标）
func edge_rect(edge: String) -> Rect2:
	var name := _edge_state(edge)
	return _canvas_rect(_anim_rect(str(_pack.entry(CharacterPack.STATES, name).get("anim", ""))), _picture_scale(CharacterPack.STATES, name))


## 帧画布上的一块（画布像素）画成 scale 这么大的画面时，相对脚底中点（position）在哪（父节点坐标）
func _canvas_rect(rect: Rect2, scale: float) -> Rect2:
	var k := _base_scale * scale
	var size := _driver.canvas_size() * k
	return Rect2(Vector2(-size.x / 2.0, -size.y) + rect.position * k, rect.size * k)


## 贴着这条边时画哪张：在看他的屏幕就探头；没在看、又贴着左右边时背靠着那条边（照她在做哪类事挑，包里没有就探头）
func _edge_state(edge: String) -> String:
	if not _seeing and edge in CharacterPack.LEAN_EDGES:
		for scene in [_scene, CharacterPack.LEAN_FALLBACK]:
			var lean := CharacterPack.STATE_LEAN % [scene, edge]
			if _pack.has_entry(CharacterPack.STATES, lean):
				return lean
	return CharacterPack.STATE_PEEK % edge


func edge() -> String:
	return _edge


## 贴着哪条边探头
func set_edge(to: String) -> void:
	if to != _edge:
		_edge = to
		_refresh_body()


## 他的屏幕在不在给她看、她在做哪类事（身体发的 scene）：贴着左右边时探头还是靠墙、靠墙画哪张跟着换
func set_doing(seeing: bool, scene: String) -> void:
	if seeing != _seeing or scene != _scene:
		_seeing = seeing
		_scene = scene
		_refresh_body()


## 来到这台的那一下：探头的包是从那条边后面滑出来、到头弹一下（靠着墙的直接出现），别的包播 enter 的帧（没有就直接出现）
func play_enter(seconds: float) -> void:
	if can_peek() and _edge != "":
		if not _peeking():
			return
		var rect := edge_rect(_edge)
		if _hide_tween != null:
			_hide_tween.kill()
		_hide = rect.size.x if _edge in ["left", "right"] else rect.size.y  # 先整个缩到那条边后面
		_next_idle = _clock + randf_range(UiStyle.PEEK_IDLE_MIN_SECONDS, UiStyle.PEEK_IDLE_MAX_SECONDS)
		_hide_tween = create_tween()
		_hide_tween.tween_property(self, "_hide", 0.0, UiStyle.PEEK_SLIDE_SECONDS).set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
		_hide_tween.tween_callback(func() -> void: _stretch_speed += UiStyle.PEEK_ARRIVE_KICK)
		return
	if not _pack.has_entry(CharacterPack.STATES, CharacterPack.STATE_ENTER):
		return
	_motion_playing = false
	_pose_active = true
	_pose_seconds = seconds
	_pose_timer.stop()
	_show(CharacterPack.STATES, CharacterPack.STATE_ENTER)


## 身体的 pose 消息可以是 pose 类，也可以是 reaction 类
func on_pose(action: String, seconds: float) -> void:
	if _held:
		return
	var category := ""
	if _pack.has_entry(Protocol.CAT_POSE, action):
		category = Protocol.CAT_POSE
	elif _pack.has_entry(Protocol.CAT_REACTION, action):
		category = Protocol.CAT_REACTION
	else:
		push_warning("[avatar] 身体用了没声明的动作：%s" % action)
		return
	if category == Protocol.CAT_REACTION and (_transitioning() or not _driver.can_overlay(category, action)):
		return  # 当面那一下反应赶上过场、或当前画面做不了（会换姿势）就算了，过场完它早过时了
	_motion_playing = false
	_pose_active = true
	_pose_seconds = seconds if seconds > 0.0 else POSE_FALLBACK_SECONDS
	if category == Protocol.CAT_REACTION:
		# 反应在当前画面上直接做（道具留着），不走过场
		_driver.show_body(category, action)
		_pose_timer.start(_pose_seconds)
	else:
		_pose_timer.stop()
		_show(category, action)


func _on_body_finished() -> void:
	# 小动作播完回待机；pose / reaction 播完停在最后一帧，等计时到点
	if _motion_playing:
		_motion_playing = false
		_refresh_body()


func _refresh_body() -> void:
	if _held or _motion_playing or _pose_active:  # 被拎着时什么都不换，放下再说
		return
	if not _online:
		_show(CharacterPack.STATES, CharacterPack.STATE_DISCONNECTED)
	elif _edge != "" and can_peek():  # 她在这台：贴着屏幕边探头看着他（11-24），没在看他屏幕时贴着左右边的靠着墙（12-02）
		_show_now(CharacterPack.STATES, _edge_state(_edge))
	else:  # 包里没有探头的画面：站着。做别的事、去睡她就不在这台了，那时画的是小房子
		_show(CharacterPack.STATES, CharacterPack.STATE_AWAKE)


## 换待机或 pose：画面键没变直接切，变了走过场；过场中再来新的，只换掉等着上的那个
func _show(category: String, name: String) -> void:
	var key := _look_key(category, name)
	if _transitioning():
		if not _swapped:
			_pending = [category, name]  # 还没换画面：换的时候用最新的
		elif key == _shown_key:
			_apply(category, name)
		else:
			_pending = [category, name]
			_start_transition()  # 已经在淡入了又要换：从当前透明度重新淡出
		return
	if key == _shown_key or _shown_key == "-":
		_apply(category, name)
		return
	_pending = [category, name]
	_start_transition()


func _look_key(category: String, name: String) -> String:
	var scene := _pack.scene(category, name)
	return "%s|%s|%s" % [_driver.look_key(category, name), scene.get("back", ""), scene.get("front", "")]


func _apply(category: String, name: String) -> void:
	_shown_key = _look_key(category, name)
	var scene := _pack.scene(category, name)
	var changed := false
	for pair in [[_back, "back"], [_front, "front"]]:
		var sprite: Sprite2D = pair[0]
		var tex := _scene_texture(scene.get(pair[1], ""))
		changed = changed or tex != sprite.texture
		sprite.texture = tex
	if category in [CharacterPack.STATES, Protocol.CAT_POSE]:  # 小动作、反应叠在当前画面上，范围、缩放不变
		var content := _anim_rect(str(_pack.entry(category, name).get("anim", "")))
		var picture := _picture_scale(category, name)
		changed = changed or content != _content or picture != _shown_scale
		_content = content
		_shown_scale = picture
		_stage.scale = Vector2.ONE * _base_scale * _shown_scale
	if changed:
		scene_changed.emit()
	_driver.show_body(category, name)
	if category == Protocol.CAT_POSE or (category == CharacterPack.STATES and name == CharacterPack.STATE_ENTER):
		_pose_timer.start(_pose_seconds)  # pose 的秒数从真正摆出来算起，不算过场


## 一个帧动画文件夹里各帧有像素的范围合起来（画布像素）；读不到是空的
func _anim_rect(anim: String) -> Rect2:
	if not _anim_rects.has(anim):
		var rect := Rect2()
		var anim_dir := _pack.dir + anim
		for f in ResourceLoader.list_directory(anim_dir):
			if not f.ends_with(".png"):
				continue
			var tex = load(anim_dir.path_join(f))
			if tex is Texture2D:
				var used := Rect2(tex.get_image().get_used_rect())
				rect = used if not rect.has_area() else rect.merge(used)
		_anim_rects[anim] = rect
	return _anim_rects[anim]


func _scene_texture(path: String) -> Texture2D:
	if path == "":
		return null
	var tex = load(_pack.dir + path)
	if not tex is Texture2D:
		push_warning("[avatar] 读不到场景道具图：%s" % (_pack.dir + path))
		return null
	return tex


func _transitioning() -> bool:
	return _transition != null and _transition.is_running()


## 淡出（含道具）→ 进度条转一会儿 → 换画面 → 淡入；时长见 UiStyle.TRANSITION_*
func _start_transition() -> void:
	if _transition != null:
		_transition.kill()
	_swapped = false
	_motion_playing = false
	var fade := UiStyle.TRANSITION_FADE_SECONDS
	_transition = create_tween()
	_transition.tween_property(_stage, "modulate:a", 0.0, fade * _stage.modulate.a)
	_transition.parallel().tween_property(_loader, "modulate:a", 1.0, fade)
	_transition.tween_interval(UiStyle.TRANSITION_HOLD_SECONDS)
	_transition.tween_callback(func():
		_swapped = true
		_apply(_pending[0], _pending[1]))
	_transition.tween_property(_stage, "modulate:a", 1.0, fade)
	_transition.parallel().tween_property(_loader, "modulate:a", 0.0, fade)
