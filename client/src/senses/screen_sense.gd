class_name ScreenSense
extends Node
## 截屏的开关和规矩（只给 ScreenSampler 用）：他那头"给屏幕"的开关（截屏开关）、"我在"、不截的程序名单，
## 和截她所在那块屏的那一下（grab）。前台是谁由 ScreenSampler 的窗口清单助手一起报。截图只在内存里，交给 Picker 就丢。

var enabled := false  # 他那头给不给屏幕（设置里的截屏开关、输入条左边那个圆开关）
var screen := 0  # 截哪块屏：她所在的那块
var presence := false
var blocklist := PackedStringArray()


const SPACES := " \t\n\r　 ﻿"  # 名字首尾去掉的空白（和窗口清单助手的 .NET Trim 一样，全角空格也去）


## 进程名在不在名单里：不分大小写，.exe 可写可不写，首尾的空白不管（耳朵认谁在出声用；前台、窗口由窗口清单助手认）
static func listed(names: PackedStringArray, process_name: String) -> bool:
	var target := normal(process_name)
	for item in names:
		if normal(item) == target:
			return true
	return false


## 名单和进程名都这样比：去掉首尾空白、小写、去掉一个 .exe（同 window_helper.ps1 的 Normal）
static func normal(name: String) -> String:
	var a := 0
	var b := name.length()
	while a < b and SPACES.contains(name[a]):
		a += 1
	while b > a and SPACES.contains(name[b - 1]):
		b -= 1
	return name.substr(a, b - a).to_lower().trim_suffix(".exe")


## 截一块屏，不带客户端自己的窗口（她、气泡、设置窗、框一块的那层）。只在截的这一下排除：
## 一直排除的话，他自己截图、录屏、共享屏幕时也看不到她。开关是同步生效的（11-08 实测）。
static func grab(screen_index: int) -> Image:
	Probe.count("截屏")
	var windows := DisplayServer.get_window_list()
	for id in windows:
		DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_EXCLUDE_FROM_CAPTURE, true, id)
	var img := DisplayServer.screen_get_image(screen_index)
	for id in windows:
		DisplayServer.window_set_flag(DisplayServer.WINDOW_FLAG_EXCLUDE_FROM_CAPTURE, false, id)
	return img
