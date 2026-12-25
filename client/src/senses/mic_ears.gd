class_name MicEars
extends Node
## 桌面的麦克风从哪来（MicSense 的来源之一）：耳朵子进程录的、消过回声的那一路（Ears.mic）。
## 音箱外放时电脑的声音会漏进麦克风，子进程拿音箱放的声音当参照减掉，所以只能在那边录（见 client/ears/ears.py）。
## 只管开、关、取，不切段、不判活没活着（那些在 MicSense）。耳朵没起来时取回来一直是空的，MicSense 照实当麦克风死了。
## 安卓上不用它（见 mic_android.gd）。

var _ears: Ears
var _got := PackedFloat32Array()  # 耳朵交来、还没取走的


func _init(ears: Ears) -> void:
	_ears = ears


## 开。已经开着就关了重开
func open() -> void:
	close()
	if _ears == null:
		return
	_ears.mic.connect(_on_mic)
	_ears.set_mic(true)


func close() -> void:
	if _ears != null and _ears.mic.is_connected(_on_mic):
		_ears.mic.disconnect(_on_mic)
		_ears.set_mic(false)
	_got = PackedFloat32Array()


## 上次取以后新进来的（SOUND_RATE 的单声道）；没开着、没有新的是空的
func take() -> PackedFloat32Array:
	var out := _got
	_got = PackedFloat32Array()
	return out


func _on_mic(samples: PackedFloat32Array) -> void:
	_got.append_array(samples)
	var most := int(Protocol.SOUND_RATE * UiStyle.MIC_CAPTURE_SECONDS)  # 一阵没取（卡住了）：多出来的丢早的
	if _got.size() > most:
		_got = _got.slice(_got.size() - most)
