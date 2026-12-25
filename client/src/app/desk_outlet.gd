class_name DeskOutlet
extends Node
## 桌面上她的话出来的地方（共用的嘴 src/app/mouth.gd 的出口）：只有字的出成气泡、响一声气泡提示音、形象换表情做小动作、嘴按字数动；
## 念了的出成带播放标和波形的气泡，放出声（不响提示音），嘴按声音的真实长度动，放完告诉嘴。
## 他关了"她的声音"时，出声说的那条只出字、角上一个划掉的小喇叭，照样响提示音。

var mouth: Mouth
var bubbles: BubbleStack
var avatar: Avatar

var _player := AudioStreamPlayer.new()
var _pop := BubblePop.new()
var _id := ""  # 正在放的那条
var _row: Control  # 它的气泡


func _ready() -> void:
	add_child(_player)
	add_child(_pop)
	_player.finished.connect(_on_finished)


func show_text(part: Dictionary, muted: bool) -> void:
	var row := bubbles.add_her(part["text"], false, muted)
	avatar.on_bubble(part["text"], part["expression"], part["motion"])
	if row != null:
		_pop.play()


func start_voice(part: Dictionary, stream: AudioStream) -> void:
	_id = part["id"]
	_row = bubbles.add_her(part["text"], true)
	bubbles.set_playing(_row, true)
	avatar.on_bubble(part["text"], part["expression"], part["motion"], stream.get_length())
	_player.stream = stream
	_player.play()


func stop_voice() -> void:
	_player.stop()
	_done()


func _on_finished() -> void:
	var id := _id
	_done()
	if id != "":
		mouth.finished(id)


## 这一条不放了：气泡回到平常的样子，开始计时淡出（气泡已经没了的不管：开隐私模式时整列清掉了）
func _done() -> void:
	_id = ""
	if is_instance_valid(_row):
		bubbles.set_playing(_row, false)
		bubbles.release(_row)
	_row = null
