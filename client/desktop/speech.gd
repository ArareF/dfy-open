extends Node
signal began(sentence: Dictionary, voiced: bool)
signal ended(id: String, more: bool)
signal receipt(message: Dictionary)
signal playback(message: Dictionary)
signal failed(words: String)
var c: Dictionary
var player := AudioStreamPlayer.new()
var pop := AudioStreamPlayer.new()  # 只出字的时候响一声
var queue: Array[Dictionary] = []
var current: Dictionary = {}
var start := 0.0
var voice := true
var mouth := 0.0
var more := false
var waiting := false
var guarded := false

func setup(config: Dictionary) -> void:
	c = config
	add_child(player)
	pop.stream = preload("res://assets/pop.wav")
	add_child(pop)
	AudioServer.add_bus()
	var bus := AudioServer.bus_count - 1
	AudioServer.set_bus_name(bus, "Voice")
	player.bus = "Voice"
	player.finished.connect(_finish)

func receive(message: Dictionary, data: PackedByteArray) -> void:
	message["bytes"] = data
	queue.append(message)
	if current.is_empty():
		_next()

func set_voice(on: bool) -> void:
	voice = on
	if not on and not current.is_empty():
		player.stop()
		if waiting:
			_release_mic()
			_begin()
		_finish()

func cancel(all: bool) -> Array:
	player.stop()
	_release_mic()
	var ids: Array = []
	if not current.is_empty():
		ids.append(current.id)
		ended.emit(current.id, false)
	current = {}
	mouth = 0
	more = false
	if all:
		for sentence in queue:
			ids.append(sentence.id)
		queue.clear()
	return ids

func _next() -> void:
	if queue.is_empty():
		return
	current = queue.pop_front()
	more = more or current.more
	if current.audio and voice:
		player.stream = AudioStreamOggVorbis.load_from_buffer(current.bytes)
		if player.stream == null:
			failed.emit("这句话的声音没能放出来。")
		else:
			waiting = true
			guarded = true
			playback.emit({"type": "voice_playback", "on": true, "id": current.id})
			return
	_begin()

func voice_ready(id: String) -> void:
	if waiting and current.id == id:
		waiting = false
		player.play()
		_begin()

func _release_mic() -> void:
	waiting = false
	if guarded:
		guarded = false
		playback.emit({"type": "voice_playback", "on": false})

func _begin() -> void:
	start = Time.get_unix_time_from_system()
	if not player.playing and not current.text.is_empty():
		pop.play()
	began.emit(current, player.playing)

func _finish() -> void:
	if current.is_empty():
		return
	_release_mic()
	receipt.emit({"type": "played", "say": current.id, "start": start, "end": Time.get_unix_time_from_system()})
	if not current.more:
		more = false
	ended.emit(current.id, current.more)
	current = {}
	mouth = 0
	_next()

func _process(_delta: float) -> void:
	if current.is_empty():
		_next()
	# 阅读时长由气泡控制，纯文字显示后下一帧就接下一句。
	if not waiting and not current.is_empty() and not player.playing:
		_finish()
	mouth = clampf(db_to_linear(AudioServer.get_bus_peak_volume_left_db(AudioServer.get_bus_index("Voice"), 0)) * c.lip_gain, 0, 1) if player.playing else 0.0
