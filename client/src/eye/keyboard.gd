class_name EyeKeyboard
## 手机上的软键盘现在占多高（逻辑像素；没起来是 0）。对话的输入条、设置那张纸都照它往上让。


static func height(window: Window) -> int:
	if not DisplayServer.has_feature(DisplayServer.FEATURE_VIRTUAL_KEYBOARD):
		return 0
	return int(DisplayServer.virtual_keyboard_get_height() / window.content_scale_factor)

