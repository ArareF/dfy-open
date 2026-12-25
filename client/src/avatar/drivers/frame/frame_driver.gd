class_name FrameDriver
extends AvatarDriver
## 帧动画驱动：身体层 + 脸层两张 AnimatedSprite2D。
## 身体层播状态 / 小动作 / 反应 / pose，脸层播表情，按身体帧声明的脸锚点叠上去；
## 身体帧写了 face: false（睡着、断开等自带脸的画面）时隐藏脸层。
## 原点是画布底边中点（脚底），上层只按"类别 + 名字"调用，不碰素材格式。

const DEFAULT_FPS := 12.0
const LOOPING_CATEGORIES := [CharacterPack.STATES, Protocol.CAT_EXPRESSION]

var _pack: CharacterPack
var _frames := SpriteFrames.new()
var _body := AnimatedSprite2D.new()
var _face := AnimatedSprite2D.new()
var _canvas := Vector2.ZERO
var _body_key := ""
var _face_anchors := []  # 当前身体动画每帧的脸锚点（Vector2）；空数组表示不叠脸
var _base_posture := ""  # 当前待机 / 活动 / pose 画面的姿势（条目的 posture）


func _ready() -> void:
	_body.centered = false
	_face.centered = true
	_body.sprite_frames = _frames
	_face.sprite_frames = _frames
	add_child(_body)
	add_child(_face)
	_body.frame_changed.connect(_place_face)
	_body.animation_finished.connect(func(): body_finished.emit())


func load_pack(pack: CharacterPack) -> void:
	_pack = pack
	_frames.remove_animation(&"default")
	for category in [CharacterPack.STATES] + Protocol.ACTION_CATEGORIES:
		for name in pack.names(category):
			_load_anim(category, name, pack.entry(category, name))
	_body.position = Vector2(-_canvas.x / 2.0, -_canvas.y)


## 画布尺寸（像素，未缩放）
func canvas_size() -> Vector2:
	return _canvas


func show_body(category: String, name: String) -> void:
	var key := _key(category, name)
	if not _frames.has_animation(key):
		push_warning("[avatar] 没有身体动画 %s" % key)
		return
	if key == _body_key and _frames.get_animation_loop(key) and _body.is_playing():
		return  # 循环中的同一个待机，不重播
	_body_key = key
	if category in [CharacterPack.STATES, Protocol.CAT_POSE]:
		_base_posture = str(_pack.entry(category, name).get("posture", ""))
	_face_anchors = _parse_face(_pack.entry(category, name), _frames.get_frame_count(key))
	_body.play(key)
	_body.frame = 0
	_place_face()


func look_key(category: String, name: String) -> String:
	return str(_pack.entry(category, name).get("anim", ""))


## 帧动画的小动作、反应是按某个姿势画的，只能叠在同姿势的画面上
func can_overlay(category: String, name: String) -> bool:
	return str(_pack.entry(category, name).get("posture", "")) == _base_posture


func show_face(expression: String) -> void:
	var key := _key(Protocol.CAT_EXPRESSION, expression)
	if not _frames.has_animation(key):
		push_warning("[avatar] 没有表情 %s" % key)
		return
	if _face.animation != key or not _face.is_playing():
		_face.play(key)


func _load_anim(category: String, name: String, entry: Dictionary) -> void:
	var anim_dir: String = _pack.dir + str(entry.get("anim", ""))
	var files := Array(ResourceLoader.list_directory(anim_dir)).filter(func(f): return f.ends_with(".png"))
	if files.is_empty():
		push_error("[avatar] 动画文件夹里没有 PNG：%s" % anim_dir)
		return
	files.sort()
	var key := _key(category, name)
	_frames.add_animation(key)
	_frames.set_animation_speed(key, float(entry.get("fps", DEFAULT_FPS)))
	_frames.set_animation_loop(key, bool(entry.get("loop", category in LOOPING_CATEGORIES)))
	for f in files:
		var tex: Texture2D = load(anim_dir.path_join(f))
		_frames.add_frame(key, tex)
		if category != Protocol.CAT_EXPRESSION and _canvas == Vector2.ZERO:
			_canvas = tex.get_size()


## face 字段：false 不叠脸；[x, y] 全程同一点；[[x, y], ...] 逐帧；缺省用包级 face_anchor
func _parse_face(entry: Dictionary, frame_count: int) -> Array:
	var face = entry.get("face", _pack.face_anchor)
	if face == null or (face is bool and not face):
		return []
	if face is Array and face.size() > 0 and face[0] is Array:
		var per_frame := []
		for i in frame_count:
			var p: Array = face[mini(i, face.size() - 1)]
			per_frame.append(Vector2(p[0], p[1]))
		return per_frame
	if face is Array and face.size() == 2:
		return [Vector2(face[0], face[1])]
	push_warning("[avatar] face 字段格式不对：%s" % str(face))
	return []


func _place_face() -> void:
	_face.visible = not _face_anchors.is_empty()
	if _face.visible:
		_face.position = _body.position + _face_anchors[mini(_body.frame, _face_anchors.size() - 1)]


func _key(category: String, name: String) -> StringName:
	return StringName(category + "/" + name)
