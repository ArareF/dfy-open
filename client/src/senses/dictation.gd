class_name Dictation
extends Node
## 系统的听写（手机，11-22）：他按住说话时用。安卓系统自带的语音识别（SpeechRecognizer，装着谷歌那一套的手机上是
## Speech Services by Google，联网识别）边听边出字，一小句一小句地出；叫停后很快给最终的整句。
## 不接原生库：识别器的回调用 JavaClassWrapper.create_proxy 收（11-22 在两台真机上验过）。
## 识别器要在安卓的界面线程上建、上调，回调也落在那条线程上，这里都转回主线程再发信号。
## 它自己不一定停（有一台静了十几秒也不结束），所以说完没有由调用方定：stop 是说完了、等最终结果，cancel 是不要了。
## 按着的时候它自己先结束了一段（他停顿久了）：那一段留着，接着再听，最后合成一整句。
## 只管识别，不碰连接、不碰界面。

signal heard(text: String)  # 到现在为止听出来的（整句，会越来越长）
signal done(text: String)  # 说完了（stop）以后最终的整句；空的是没听出话
signal failed(why: String)  # 没成：识别不了、没给录音权限、中途出错（这一次到此为止）

const PERMISSION := "android.permission.RECORD_AUDIO"
const LISTENER := "android.speech.RecognitionListener"
const ACTION := "android.speech.action.RECOGNIZE_SPEECH"
const EXTRA_MODEL := "android.speech.extra.LANGUAGE_MODEL"
const EXTRA_LANGUAGE := "android.speech.extra.LANGUAGE"
const EXTRA_PARTIAL := "android.speech.extra.PARTIAL_RESULTS"
const RESULTS := "results_recognition"
const NOTHING_HEARD := [6, 7]  # 系统的错误码：一直没人说话、没听出话。不算出错，这一段是空的

enum State { IDLE, LISTENING, STOPPING }

var _state := State.IDLE
var _lang := ""
var _kept := ""  # 按着的时候识别器自己结束掉的那几段
var _now := ""  # 正在听的这一段到现在为止的字
var _activity: Object
var _recognizers: Object
var _intents: Object
var _rec: Object  # 只在界面线程上碰
var _listener: Object
var _sink: Sink


## 系统的回调落在这上面（界面线程）：把字取出来，转回主线程
class Sink extends RefCounted:
	var owner: Dictation

	func _text(bundle) -> String:
		if bundle == null:
			return ""
		var list = bundle.getStringArrayList(RESULTS)
		if list == null or int(list.size()) == 0:
			return ""
		return str(list.get(0).toString())

	func onReadyForSpeech(_params) -> void: pass
	func onBeginningOfSpeech() -> void: pass
	func onRmsChanged(_level) -> void: pass
	func onBufferReceived(_buffer) -> void: pass
	func onEndOfSpeech() -> void: pass
	func onEvent(_type, _params) -> void: pass
	func onSegmentResults(_bundle) -> void: pass
	func onEndOfSegmentedSession() -> void: pass
	func onLanguageDetection(_bundle) -> void: pass
	func onPartialResults(bundle) -> void: owner.got_partial.call_deferred(_text(bundle))
	func onResults(bundle) -> void: owner.got_final.call_deferred(_text(bundle))
	func onError(code) -> void: owner.got_error.call_deferred(int(code))


func _ready() -> void:
	if not Engine.has_singleton("AndroidRuntime"):
		return
	_activity = Engine.get_singleton("AndroidRuntime").getActivity()
	_recognizers = JavaClassWrapper.wrap("android.speech.SpeechRecognizer")
	_intents = JavaClassWrapper.wrap("android.content.Intent")
	if _recognizers == null or _intents == null or not bool(_recognizers.isRecognitionAvailable(_activity)):
		_activity = null  # 这台没有识别服务
		return
	_sink = Sink.new()
	_sink.owner = self
	_listener = JavaClassWrapper.create_proxy(_sink, PackedStringArray([LISTENER]))


## 这台能不能听写（安卓上、装着识别服务）
func available() -> bool:
	return _activity != null and _listener != null


func is_listening() -> bool:
	return _state != State.IDLE


## 开始听 lang 这种话（"zh-CN"、"ja-JP"）。没给录音权限就先去要，这一次算没成
func start(lang: String) -> void:
	if not available() or _state != State.IDLE:
		return
	if not PERMISSION in OS.get_granted_permissions():
		OS.request_permissions()
		failed.emit("没给录音权限")
		return
	_lang = lang
	_kept = ""
	_now = ""
	_state = State.LISTENING
	_listen()


## 说完了：叫它停，最终的整句从 done 来
func stop() -> void:
	if _state != State.LISTENING:
		return
	_state = State.STOPPING
	_ui(func() -> void:
		if _rec != null:
			_rec.stopListening())


## 不要了：停下，什么都不交
func cancel() -> void:
	if _state == State.IDLE:
		return
	_state = State.IDLE
	_ui(func() -> void:
		if _rec != null:
			_rec.cancel())


## 离开面对面：识别器还给系统
func shutdown() -> void:
	_state = State.IDLE
	if _activity == null:
		return
	_ui(func() -> void:
		if _rec != null:
			_rec.destroy()
			_rec = null)


func _listen() -> void:
	var lang := _lang
	_ui(func() -> void:
		if _rec == null:
			_rec = _recognizers.createSpeechRecognizer(_activity)
			_rec.setRecognitionListener(_listener)
		var intent: Object = _intents.Intent(ACTION)
		intent.putExtra(EXTRA_MODEL, "free_form")
		intent.putExtra(EXTRA_LANGUAGE, lang)
		intent.putExtra(EXTRA_PARTIAL, true)
		_rec.startListening(intent)
		var error := JavaClassWrapper.get_exception()
		if error != null:
			got_error.call_deferred(-1))


func _ui(work: Callable) -> void:
	_activity.runOnUiThread(JavaClassWrapper.create_sam_callback("java.lang.Runnable", work))


## 中间的一截。系统会夹着送空的、送比刚才短的开头那半句：不让显示出来的字缩回去
func got_partial(text: String) -> void:
	if _state == State.IDLE or text == "" or _now.begins_with(text):
		return
	_now = text
	heard.emit(_kept + _now)


## 这一段的最终结果。还按着（识别器自己结束的）：留下这一段，接着听；说完了：交整句
func got_final(text: String) -> void:
	if _state == State.IDLE:
		return
	_kept += text if text != "" else _now
	_now = ""
	if _state == State.LISTENING:
		heard.emit(_kept)
		_listen()
		return
	_state = State.IDLE
	done.emit(_kept)


## 出错。没听出话不算错（这一段是空的，照最终结果走）；别的这一次到此为止，已经听出来的照样交
func got_error(code: int) -> void:
	if _state == State.IDLE:
		return
	if code in NOTHING_HEARD:
		got_final("")
		return
	push_warning("[dictation] 系统的语音识别出错：%d" % code)
	var text := _kept + _now
	var stopping := _state == State.STOPPING
	_state = State.IDLE
	if stopping and text != "":
		done.emit(text)
	else:
		failed.emit("识别出错（%d）" % code)
