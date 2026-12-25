class_name BubblePop
extends Node
## 无语音气泡弹出时的轻柔提示音（软糯水泡）：桌面（DeskOutlet）和手机（Eye）共用。
## 仅在 show_text（没有可播放语音时）触发；只要该条气泡会播人声，
## Mouth 走的是 start_voice，不会触发这里。不受"放她的声音"开关静音，带短冷却防连发叠音。

const RATE := 44100
const SECONDS := 0.075
const FREQ_START := 380.0
const FREQ_MAX := 1150.0
const FREQ_TAU := 0.042
const ATTACK_TAU := 0.004
const DECAY_TAU := 0.022
const H2_GAIN := 0.12
const H2_TAU := 0.012
const TAIL_SECONDS := 0.008
const PEAK := 0.78
const PCM_SCALE := 32767.0

static var _cached_pcm := PackedByteArray()

## 当前时刻（毫秒），测试可替换
var clock: Callable = Time.get_ticks_msec
var _player: AudioStreamPlayer
var _last_ms := -1


func _ready() -> void:
	_player = AudioStreamPlayer.new()
	_player.stream = sound()
	_player.volume_db = UiStyle.BUBBLE_POP_VOLUME_DB
	add_child(_player)


## 播一声气泡提示音；落在冷却期内不重播，返回本次是否实际触发
func play() -> bool:
	var now: int = clock.call()
	if _last_ms >= 0 and now - _last_ms < UiStyle.BUBBLE_POP_COOLDOWN_MS:
		return false
	_last_ms = now
	if _player != null and _player.is_inside_tree():
		_player.play()
	return true


## 进程内只合成一次 PCM，每次返回轻量 AudioStreamWAV（不往 static var 里存 Resource）
static func sound() -> AudioStreamWAV:
	if _cached_pcm.is_empty():
		var count := int(RATE * SECONDS)
		var samples := PackedFloat32Array()
		samples.resize(count)
		var phase := 0.0
		var tail_start := maxi(0, count - int(RATE * TAIL_SECONDS))
		var peak := 0.0
		for i in count:
			var t := float(i) / float(RATE)
			var freq := minf(FREQ_MAX, FREQ_START * exp(t / FREQ_TAU))
			phase += TAU * freq / float(RATE)
			var env := (1.0 - exp(-t / ATTACK_TAU)) * exp(-t / DECAY_TAU)
			var h2 := H2_GAIN * exp(-t / H2_TAU)
			var s := (sin(phase) + h2 * sin(phase * 2.0)) * env
			if i >= tail_start:
				var u := float(i - tail_start) / float(maxi(1, count - tail_start))
				s *= 0.5 * (1.0 + cos(PI * u))
			samples[i] = s
			peak = maxf(peak, absf(s))
		var gain := PEAK / peak if peak > 1e-6 else 1.0
		var pcm := PackedByteArray()
		pcm.resize(count * 2)
		for i in count:
			var q := int(roundf(clampf(samples[i] * gain, -1.0, 1.0) * PCM_SCALE))
			pcm.encode_s16(i * 2, q)
		_cached_pcm = pcm
	var stream := AudioStreamWAV.new()
	stream.format = AudioStreamWAV.FORMAT_16_BITS
	stream.mix_rate = RATE
	stream.stereo = false
	stream.data = _cached_pcm
	return stream
