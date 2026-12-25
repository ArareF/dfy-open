extends SceneTree
## "我在"判定的检查，不起助手、不用真等。跑法见 client/CLAUDE.md。

const MIN := 60 * 1000

var _failed := 0


func _init() -> void:
	_starts_on()
	_idle_turns_off_after_five_minutes()
	_input_relights_at_once()
	_fullscreen_counts_and_lingers()
	_sustained_audio_counts()
	_notification_ding_does_not()
	_manual_off_stays_off_until_manual_on()
	_touch_lights_before_next_sample()
	print("presence_test: %s" % ("通过" if _failed == 0 else "%d 条失败" % _failed))
	quit(1 if _failed > 0 else 0)


func _sense() -> PresenceSense:
	var s := PresenceSense.new()
	root.add_child(s)
	return s


func _check(label: String, got: bool, want: bool) -> void:
	if got != want:
		_failed += 1
		printerr("失败：%s，预期 %s，实际 %s" % [label, want, got])


func _starts_on() -> void:
	_check("没有采样时开着就算在", _sense().is_on(), true)


func _idle_turns_off_after_five_minutes() -> void:
	var s := _sense()
	s.sample(0, 5 * MIN - 1, false, 0.0)
	_check("差一点 5 分钟还亮着", s.is_on(), true)
	s.sample(1, 5 * MIN, false, 0.0)
	_check("满 5 分钟熄", s.is_on(), false)


func _input_relights_at_once() -> void:
	var s := _sense()
	s.sample(0, 6 * MIN, false, 0.0)
	s.sample(2000, 100, false, 0.0)
	_check("键鼠一动马上亮", s.is_on(), true)


func _fullscreen_counts_and_lingers() -> void:
	var s := _sense()
	s.sample(0, 20 * MIN, true, 0.0)
	_check("全屏算在", s.is_on(), true)
	s.sample(5 * MIN - 1, 25 * MIN, false, 0.0)
	_check("全屏结束后还没满 5 分钟", s.is_on(), true)
	s.sample(5 * MIN, 25 * MIN, false, 0.0)
	_check("全屏结束满 5 分钟熄", s.is_on(), false)


func _sustained_audio_counts() -> void:
	var s := _sense()
	s.sample(0, 20 * MIN, false, 0.5)
	s.sample(2000, 20 * MIN, false, 0.5)
	s.sample(4000, 20 * MIN, false, 0.5)
	_check("持续出声算在", s.is_on(), true)
	s.sample(4000 + 5 * MIN - 1, 25 * MIN, false, 0.0)
	_check("声音停了还没满 5 分钟", s.is_on(), true)
	s.sample(4000 + 5 * MIN, 25 * MIN, false, 0.0)
	_check("声音停了满 5 分钟熄", s.is_on(), false)


func _notification_ding_does_not() -> void:
	var s := _sense()
	s.sample(0, 20 * MIN, false, 0.0)
	s.sample(2000, 20 * MIN, false, 0.8)
	s.sample(4000, 20 * MIN, false, 0.8)
	s.sample(6000, 20 * MIN, false, 0.0)
	_check("一声提示音不算在", s.is_on(), false)


func _manual_off_stays_off_until_manual_on() -> void:
	var s := _sense()
	s.set_manual(false)
	_check("手动熄当即生效", s.is_on(), false)
	s.sample(2000, 0, true, 0.5)
	_check("手动熄后有动静也不亮", s.is_on(), false)
	s.set_manual(true)
	_check("手动打开就亮", s.is_on(), true)
	s.sample(4000, 6 * MIN, false, 0.0)
	_check("手动打开后回到自动判", s.is_on(), true)  # 打开那一下算动过，还在 5 分钟内


func _touch_lights_before_next_sample() -> void:
	var s := _sense()
	s.sample(0, 6 * MIN, false, 0.0)
	var order: Array[bool] = []
	s.changed.connect(func(on): order.append(on))
	s.touch()
	_check("发话前先亮", s.is_on(), true)
	_check("亮的信号当场发出", order == [true], true)
