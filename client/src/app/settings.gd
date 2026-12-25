class_name Settings
extends RefCounted
## 本机设置：user://settings.cfg。首次运行按 config/settings.example.cfg 生成。
## 令牌和地址只在本机，不进仓库。

const PATH := "user://settings.cfg"
const EXAMPLE_PATH := "res://config/settings.example.cfg"
const DEVICE_FALLBACK := "桌宠"
const NO_ANCHOR := Vector2(-1, -1)

var url := ""
var token := ""
var device := ""        # 这台设备在身体那边的名字，1～20 个字；留空用电脑名
var privacy := false    # 隐私模式，退出后保留
var character := ""
var screen_enabled := true  # 桌面：他那头给不给屏幕（截屏开关），默认开（11-08 用户定），输入条左边、右键菜单、设置里能关
var sound_enabled := false  # 桌面：他那头开不开麦克风，拨过以后记着，默认关。手机每次进面对面都从关着开始，不记
var voice_enabled := true  # 桌面：他那头放不放她的声音，默认放；关了她出声说的只出字。手机同上，不记
var audio_enabled := true  # 桌面：开着麦克风时也让她听电脑里的声音（只录、交身体写字，不录名单里的程序），默认开
var blocklist := PackedStringArray()
var hotkey := ""
var screen_origin := Vector2i.ZERO  # 上次在哪块屏（那块屏的左上角）
var anchor := NO_ANCHOR             # 上次形象脚底中点在那块屏上的位置（逻辑像素）
var figure_scale := 1.0             # 桌面：形象大小（她、房子、屋里一起），设置里的滑条
var column_scale := 1.0             # 桌面：聊天列大小（气泡、输入条），设置里的滑条
var camera_front := false           # 手机端：用前摄
var speech_lang := "zh-CN"         # 手机端：按住说话时他说的是哪种话（交给系统的语音识别，zh-CN、ja-JP 这样写）
var saved_md5 := ""                 # 自己上次存下的文件内容：开发模式据此分辨设置是不是被外面改了


static func load_or_create() -> Settings:
	var cfg := ConfigFile.new()
	var err := cfg.load(PATH)
	if err != OK:
		if err != ERR_FILE_NOT_FOUND:
			push_error("[settings] 读取 %s 失败：%s，改用样例默认值" % [PATH, error_string(err)])
		var example_err := cfg.load(EXAMPLE_PATH)
		if example_err != OK:
			push_error("[settings] 读取样例 %s 失败：%s" % [EXAMPLE_PATH, error_string(example_err)])
	var s := Settings.new()
	s.url = str(cfg.get_value("body", "url", ""))
	s.token = str(cfg.get_value("body", "token", ""))
	s.device = clean_device(str(cfg.get_value("body", "device", "")))
	if s.device == "":
		s.device = clean_device(OS.get_environment("COMPUTERNAME"))
	if s.device == "" and OS.has_feature("mobile"):
		s.device = clean_device(OS.get_model_name())
	if s.device == "":
		s.device = DEVICE_FALLBACK
	s.privacy = bool(cfg.get_value("body", "privacy", false))
	s.character = str(cfg.get_value("avatar", "character", ""))
	s.screen_enabled = bool(cfg.get_value("screen", "enabled", true))
	s.audio_enabled = bool(cfg.get_value("screen", "audio", true))
	s.sound_enabled = bool(cfg.get_value("give", "sound", false))
	s.voice_enabled = bool(cfg.get_value("give", "voice", true))
	s.blocklist = PackedStringArray(cfg.get_value("screen", "blocklist", []))
	s.hotkey = str(cfg.get_value("input", "hotkey", ""))
	var origin = cfg.get_value("window", "screen_origin", Vector2i.ZERO)
	s.screen_origin = origin if origin is Vector2i else Vector2i.ZERO
	var at = cfg.get_value("window", "anchor", NO_ANCHOR)
	s.anchor = at if at is Vector2 else NO_ANCHOR
	s.figure_scale = clean_scale(cfg.get_value("look", "figure_scale", 1.0))
	s.column_scale = clean_scale(cfg.get_value("look", "column_scale", 1.0))
	s.camera_front = bool(cfg.get_value("camera", "front", false))
	s.speech_lang = str(cfg.get_value("speech", "lang", "zh-CN"))
	if err == ERR_FILE_NOT_FOUND:
		s.save()
	return s


## 滑条存下的大小：不是数、超出滑条范围的拉回范围里
static func clean_scale(value) -> float:
	if not (value is float or value is int):
		return 1.0
	return clampf(float(value), UiStyle.SCALE_MIN, UiStyle.SCALE_MAX)


## 设备名：身体按 Python 的 isprintable 判断，控制字符和普通空格以外的空白（全角空格、不换行空格等）
## 都会被拒，首尾不能有空格，最多 20 个字。这里把这些字符去掉再截断
static func clean_device(name: String) -> String:
	var out := ""
	for ch in name:
		var c := ch.unicode_at(0)
		var bad := c < 0x20 or (c >= 0x7F and c <= 0xA0) or c == 0x1680 or (c >= 0x2000 and c <= 0x200F) 			or (c >= 0x2028 and c <= 0x202F) or (c >= 0x205F and c <= 0x206F) or c == 0x3000 or c == 0xFEFF
		if not bad:
			out += ch
	return out.strip_edges().left(Protocol.DEVICE_MAX_CHARS).strip_edges()


func save() -> void:
	var cfg := ConfigFile.new()
	cfg.set_value("body", "url", url)
	cfg.set_value("body", "token", token)
	cfg.set_value("body", "device", device)
	cfg.set_value("body", "privacy", privacy)
	cfg.set_value("avatar", "character", character)
	cfg.set_value("screen", "enabled", screen_enabled)
	cfg.set_value("screen", "audio", audio_enabled)
	cfg.set_value("screen", "blocklist", Array(blocklist))
	cfg.set_value("give", "sound", sound_enabled)
	cfg.set_value("give", "voice", voice_enabled)
	cfg.set_value("camera", "front", camera_front)
	cfg.set_value("speech", "lang", speech_lang)
	cfg.set_value("input", "hotkey", hotkey)
	cfg.set_value("window", "screen_origin", screen_origin)
	cfg.set_value("window", "anchor", anchor)
	cfg.set_value("look", "figure_scale", figure_scale)
	cfg.set_value("look", "column_scale", column_scale)
	var err := cfg.save(PATH)
	if err != OK:
		push_error("[settings] 保存 %s 失败：%s" % [PATH, error_string(err)])
	saved_md5 = FileAccess.get_md5(PATH)
