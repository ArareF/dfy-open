class_name MicAndroid
extends Node
## 安卓的麦克风从哪来（MicSense 的来源之一，11-23）：直接用系统的录音（android.media.AudioRecord），不经过 Godot 的麦克风。
## Godot 4.7.2 在安卓上录音的回调往缓冲里写时不加锁，混音那头同时在读，麦克风开久了会崩
## （11-23 真机上的崩溃记录，对着引擎的 platform/android/audio_driver_opensl.cpp 看的）。
## 不接原生库，经 JavaClassWrapper 调。系统直接给 Protocol.SOUND_RATE 的 16 位单声道，不用降采样；
## 声音攒在系统那头（留 MIC_CAPTURE_SECONDS：熄屏时帧率降下来、主线程卡一下都不丢），每次取都取空。
## 字节数组没法直接从 Java 传回来（ByteBuffer.array() 经桥接回来的是个 Java 对象，数组参数又只收这边的数组），
## 所以让 Java 编成 base64 的字符串交回来，这边再解开（11-23 真机上量的：取一次 1～3 毫秒，41 秒没丢）。
## 只管开、关、取，不切段、不判活没活着（那些在 MicSense）。

const SOURCE_MIC := 1  # MediaRecorder.AudioSource.MIC
const CHANNEL_IN_MONO := 16  # AudioFormat.CHANNEL_IN_MONO
const ENCODING_PCM_16BIT := 2  # AudioFormat.ENCODING_PCM_16BIT
const READ_NON_BLOCKING := 1  # AudioRecord.READ_NON_BLOCKING：没有新的就马上回来
const STATE_INITIALIZED := 1  # AudioRecord.STATE_INITIALIZED
const CHUNK_BYTES := 8000  # 一次最多取多少（0.25 秒）；系统那头攒得多就接着取

var _records: Object  # android.media.AudioRecord 这个类；别的平台是 null
var _rec: Object  # 开着的那一个录音；没开着是 null
var _buf: Object  # 接数据的直接缓冲（java.nio.ByteBuffer）
var _encoder: Object  # java.util.Base64 的编码器
var _charset: Object


func _init() -> void:
	if not Engine.has_singleton("AndroidRuntime"):
		return
	_records = JavaClassWrapper.wrap("android.media.AudioRecord")
	_buf = JavaClassWrapper.wrap("java.nio.ByteBuffer").allocateDirect(CHUNK_BYTES)
	_encoder = JavaClassWrapper.wrap("java.util.Base64").getEncoder()
	_charset = JavaClassWrapper.wrap("java.nio.charset.Charset").forName("ISO-8859-1")


## 引擎自己那一路录音关掉。给了录音权限的那一下，Godot 会自己开一路（不管有没有人要），就是会崩的那一路
static func stop_engine_input() -> void:
	AudioServer.set_input_device_active(false)


## 开。已经开着就关了重开；开不成（没权限、设备被占着）就是没开着，take 一直是空的
func open() -> void:
	close()
	if _records == null:
		return
	var bytes_per_second := Protocol.SOUND_RATE * 2
	var room := maxi(int(UiStyle.MIC_CAPTURE_SECONDS * bytes_per_second),
		int(_records.getMinBufferSize(Protocol.SOUND_RATE, CHANNEL_IN_MONO, ENCODING_PCM_16BIT)))
	_rec = _records.AudioRecord(SOURCE_MIC, Protocol.SOUND_RATE, CHANNEL_IN_MONO, ENCODING_PCM_16BIT, room)
	var error = JavaClassWrapper.get_exception()
	if error == null and _rec != null and int(_rec.getState()) == STATE_INITIALIZED:
		_rec.startRecording()
		error = JavaClassWrapper.get_exception()
		if error == null:
			print("[mic] 开始听（系统的录音，%d 赫兹）" % Protocol.SOUND_RATE)
			return
	push_warning("[mic] 系统的录音开不起来：%s" % error)
	close()


func close() -> void:
	if _rec == null:
		return
	if int(_rec.getState()) == STATE_INITIALIZED:  # 没初始化成的那一个不能停，只能放掉
		_rec.stop()
	_rec.release()
	_rec = null


## 上次取以后新进来的（SOUND_RATE 的单声道）；没开着、没有新的是空的。
## 系统说这一个录音不行了（read 回负数：声音服务重启了之类）就关掉，之后由 MicSense 当它死了、隔一阵重开
func take() -> PackedFloat32Array:
	var out := PackedFloat32Array()
	while _rec != null:
		var n := int(_rec.read(_buf, CHUNK_BYTES, READ_NON_BLOCKING))
		if n < 0:
			push_warning("[mic] 系统的录音取不到了（%d）" % n)
			close()
			break
		if n == 0:
			break
		_buf.position(0)
		_buf.limit(n)
		var raw := Marshalls.base64_to_raw(str(_charset.decode(_encoder.encode(_buf)).toString()))
		_buf.clear()
		var at := out.size()
		out.resize(at + raw.size() / 2)
		for i in raw.size() / 2:
			out[at + i] = raw.decode_s16(i * 2) / 32768.0
		if n < CHUNK_BYTES:
			break
	return out
