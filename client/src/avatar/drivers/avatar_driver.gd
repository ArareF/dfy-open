class_name AvatarDriver
extends Node2D
## 形象驱动的接口：avatar 只按"类别 + 名字"调用这些方法，不碰素材格式。
## 原点是画布底边中点（脚底）。各驱动的素材写法见 docs/素材规范.md。

## 一次性的身体动画（小动作、反应、pose）播完
@warning_ignore("unused_signal")
signal body_finished


func load_pack(_pack: CharacterPack) -> void:
	pass


## 画布尺寸（像素，未缩放）
func canvas_size() -> Vector2:
	return Vector2.ZERO


func show_body(_category: String, _name: String) -> void:
	pass


## 这个条目画出来属于哪一套画面（同一个绑定 / 同一段帧动画）。avatar 换待机或 pose 时，
## 键变了就走过场（淡出 → 进度条 → 淡入），键相同直接切
func look_key(_category: String, _name: String) -> String:
	return ""


## 小动作 / 反应能不能叠在当前画面上做而不换姿势（坐着时不能突然站起来点头）。
## 条目的 posture 是画面里的姿势，省略是站着；avatar 做小动作、反应前先问这个
func can_overlay(_category: String, _name: String) -> bool:
	return true


func show_face(_expression: String) -> void:
	pass


## 说话时嘴动 seconds 秒；不支持口型的驱动忽略
func talk(_seconds: float) -> void:
	pass


## 鼠标触碰只在支持局部变形的画面上生效。传入全局画布坐标。
func touch_zone(_point: Vector2) -> String:
	return ""


func touch(_point: Vector2, _pet: bool) -> void:
	pass


func cancel_touch() -> void:
	pass
