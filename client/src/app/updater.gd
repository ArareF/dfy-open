class_name Updater
extends Node
## 检查更新（11-08）：装好的客户端（导出版，exe 旁边有 version.txt）从服务器监视器的发布目录取 latest.json，
## 版本和自己不一样就下安装包、核对 sha256、静默装上并发 installing（主场景退出），安装包装完把它重新打开。
## 从工程目录跑（编辑器、Godot 带 --path）时不检查：那是开发用的，代码就是仓库里的。格式见交接文档"检查更新"。
## 手机端（11-21）走同一套，三处不一样：版本号在包里（VERSION_RES，发版脚本写的；手动导出的调试包没有，不检查）、
## 取的是手机那份清单和 apk、装是把 apk 交给系统的安装界面（安卓不让应用自己悄悄装，要他点一下"更新"），应用不用退。
## 手机的摘要页照 downloading / handed / finished 画右上角那颗贴纸（11-28）；他在安装界面点了取消，open_again() 再叫一次。

signal finished(result: String, detail: String)  # 没装新版就结束：RESULT_LATEST（detail 是版本）/ RESULT_FAILED（detail 是原因）
signal installing  # 安装包起来了，该退出了
signal downloading(fraction: float)  # 查到新版、在下：下了几成（0～1；服务器没说多大时是 -1）
signal handed  # 手机端：下好的 apk 交给系统的安装界面了

const RESULT_LATEST := "latest"
const RESULT_FAILED := "failed"
const VERSION_FILE := "version.txt"
const VERSION_RES := "res://release_version.txt"  # 手机端的版本号（scripts/release_client.py 的 PHONE_VERSION_FILE）
const DOWNLOAD_DIR := "user://updates"
const VERSION_MAX_CHARS := 64
const HASH_CHUNK := 1 << 20
const INSTALLER_ARGS := ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
const APK_PROVIDER_SUFFIX := ".fileprovider"  # Godot 的安卓模板自带的 FileProvider：包名加这一截，应用自己的文件目录整个能交出去
const APK_MIME := "application/vnd.android.package-archive"
const INTENT_VIEW := "android.intent.action.VIEW"
const INTENT_GRANT_READ := 1  # Intent.FLAG_GRANT_READ_URI_PERMISSION

enum Stage { IDLE, MANIFEST, DOWNLOAD }

var _http := HTTPRequest.new()
var _stage := Stage.IDLE
var _base := ""        # 发布目录的地址（https://机器名/client/）
var _expect := {}      # 正在下的那一版：version、file、sha256
var _file_re := RegEx.create_from_string("^[A-Za-z0-9][A-Za-z0-9._-]*\\.%s$" % ("apk" if _phone() else "exe"))
var _sha_re := RegEx.create_from_string("^[0-9a-f]{64}$")


func _ready() -> void:
	add_child(_http)
	_http.request_completed.connect(_on_completed)
	_clear_downloads()
	set_process(false)


## 在下的时候隔一帧报一次下了几成
func _process(_delta: float) -> void:
	downloading.emit(_fraction())


func _fraction() -> float:
	var total := _http.get_body_size()
	return clampf(float(_http.get_downloaded_bytes()) / total, 0.0, 1.0) if total > 0 else -1.0


## 装好的版本号；从工程目录跑时是空的
static func local_version() -> String:
	if not OS.has_feature("template"):
		return ""
	if _phone():
		return FileAccess.get_file_as_string(VERSION_RES).strip_edges() if FileAccess.file_exists(VERSION_RES) else ""
	var path := OS.get_executable_path().get_base_dir().path_join(VERSION_FILE)
	return FileAccess.get_file_as_string(path).strip_edges() if FileAccess.file_exists(path) else ""


static func _phone() -> bool:
	return OS.has_feature("android")


static func installed() -> bool:
	return local_version() != ""


## 通道地址 → 发布目录：wss://机器名:10000/ → https://机器名/client/
static func release_base(body_url: String) -> String:
	var site := Protocol.site(body_url)
	return site + Protocol.UPDATE_ROUTE if site != "" else ""


func busy() -> bool:
	return _stage != Stage.IDLE


func check(body_url: String) -> void:
	if busy() or not installed():
		return
	_base = release_base(body_url)
	if _base == "":
		finished.emit(RESULT_FAILED, "设置里没有服务器地址")
		return
	_request(Stage.MANIFEST, _base + (Protocol.UPDATE_MANIFEST_PHONE if _phone() else Protocol.UPDATE_MANIFEST), "", UiStyle.UPDATE_CHECK_TIMEOUT_SECONDS)


func _request(stage: Stage, url: String, save_to: String, timeout: float) -> void:
	_stage = stage
	set_process(stage == Stage.DOWNLOAD)
	_http.download_file = save_to
	_http.timeout = timeout
	var err := _http.request(url)
	if err != OK:
		_fail("请求 %s 没发出去：%s" % [url, error_string(err)])


func _on_completed(result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
	set_process(false)
	if result != HTTPRequest.RESULT_SUCCESS or code != 200:
		_fail("服务器没给（%s）" % ("HTTP %d" % code if result == HTTPRequest.RESULT_SUCCESS else "结果 %d" % result))
		return
	match _stage:
		Stage.MANIFEST:
			_on_manifest(body.get_string_from_utf8())
		Stage.DOWNLOAD:
			_on_downloaded()


func _on_manifest(text: String) -> void:
	var data = JSON.parse_string(text)
	if not data is Dictionary or not data.get("version") is String or not data.get("file") is String \
			or not data.get("sha256") is String:
		_fail("latest.json 的格式不对")
		return
	var version: String = data.version.strip_edges()
	if version == "" or version.length() > VERSION_MAX_CHARS or _file_re.search(data.file) == null \
			or _sha_re.search(data.sha256) == null:
		_fail("latest.json 里的版本、文件名或校验和不对")
		return
	if version == local_version():
		_stage = Stage.IDLE
		finished.emit(RESULT_LATEST, version)
		return
	_expect = {"version": version, "file": data.file, "sha256": data.sha256}
	DirAccess.make_dir_recursive_absolute(DOWNLOAD_DIR)
	print("[update] 有新版 %s（现在 %s），开始下载" % [version, local_version()])
	_request(Stage.DOWNLOAD, _base + data.file, DOWNLOAD_DIR.path_join(data.file), UiStyle.UPDATE_DOWNLOAD_TIMEOUT_SECONDS)
	if _stage == Stage.DOWNLOAD:
		downloading.emit(0.0)


func _on_downloaded() -> void:
	var path := DOWNLOAD_DIR.path_join(_expect.file)
	var digest := _sha256(path)
	if digest != _expect.sha256:
		DirAccess.remove_absolute(path)
		_fail("下下来的安装包校验和对不上")
		return
	if _phone():
		_stage = Stage.IDLE
		open_again()
		return
	var pid := OS.create_process(ProjectSettings.globalize_path(path), INSTALLER_ARGS)
	if pid <= 0:
		_fail("安装包起不来")
		return
	print("[update] 安装包 %s 起来了，退出等它装完重开" % _expect.version)
	installing.emit()


## 手机端：把下好的那个 apk 交给系统的安装界面（下完自己叫一次；他点了取消，摘要页那颗贴纸再叫）
func open_again() -> void:
	if busy() or _expect.is_empty():
		return
	var error := _open_apk(ProjectSettings.globalize_path(DOWNLOAD_DIR.path_join(_expect.file)))
	if error != "":
		_fail("安装界面叫不出来：%s" % error)
		return
	print("[update] %s 交给系统的安装界面了" % _expect.version)
	handed.emit()


## 把下好的 apk 交给系统的安装界面。返回出了什么错，没错是空的
func _open_apk(path: String) -> String:
	var activity: Object = Engine.get_singleton("AndroidRuntime").getActivity()
	var files: Object = JavaClassWrapper.wrap("java.io.File")
	var provider: Object = JavaClassWrapper.wrap("androidx.core.content.FileProvider")
	var intents: Object = JavaClassWrapper.wrap("android.content.Intent")
	var uri: Object = provider.getUriForFile(activity, activity.getPackageName() + APK_PROVIDER_SUFFIX, files.File(path))
	var intent: Object = intents.Intent(INTENT_VIEW)
	intent.setDataAndType(uri, APK_MIME)
	intent.addFlags(INTENT_GRANT_READ)
	activity.startActivity(intent)
	var error := JavaClassWrapper.get_exception()
	return "" if error == null else str(error)


func _sha256(path: String) -> String:
	var f := FileAccess.open(path, FileAccess.READ)
	if f == null:
		return ""
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	while f.get_position() < f.get_length():
		ctx.update(f.get_buffer(HASH_CHUNK))
	return ctx.finish().hex_encode()


func _fail(detail: String) -> void:
	_stage = Stage.IDLE
	set_process(false)
	push_warning("[update] " + detail)
	finished.emit(RESULT_FAILED, detail)


## 上回下的安装包已经装过了（或者没装成），启动时清掉
func _clear_downloads() -> void:
	if not DirAccess.dir_exists_absolute(DOWNLOAD_DIR):
		return
	for name in DirAccess.get_files_at(DOWNLOAD_DIR):
		var err := DirAccess.remove_absolute(DOWNLOAD_DIR.path_join(name))
		if err != OK:
			push_warning("[update] 清不掉上回的安装包 %s：%s" % [name, error_string(err)])
