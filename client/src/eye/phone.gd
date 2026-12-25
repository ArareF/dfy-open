extends Control
## 手机端的根（11-21，设计稿 docs/新框架/手机端入口设计稿.html）：两层。
## 第一层是摘要页（EyeHome）：打开应用先到这里，隔一阵向服务器的监视器要一次她的状态（Vitals）画出来，只看、不连她。
## 第二层是面对面（Eye）：点摘要页底下那颗按钮才建出来，这时才连身体、才算他在这台；返回（那一层的返回按钮、
## 系统的返回键）就断开、整个拆掉，回到摘要页。
## 设置（地址、令牌、设备名，EyeSettingsSheet）是整个应用的，挂在摘要页右上角的齿轮上；还没填过地址时它自己升起来、收不掉。
## 检查更新（Updater，发版脚本出的包才有）：启动 10 秒后查一次；查到新版起，摘要页齿轮左边那颗贴纸跟着它画：
## 在下、下好了（点它再叫出系统的安装界面）、没下成（点它重查）。没查到新版时查没查成都不显示。
## 返回键：面对面里先问那一层（熄着屏先亮回来），没用掉就回摘要页；摘要页上先收设置，没得收才退出应用。

var _settings: Settings
var _vitals: Vitals
var _home: EyeHome
var _sheet: EyeSettingsSheet
var _eye: Eye  # 面对面那一层；在摘要页时是 null
var _updater: Updater  # 装着发版脚本出的包才有
var _view := Vitals.blank()  # 摘要页现在画的那一份
var _back_ms := 0  # 上一次处理完返回键是什么时候


func _ready() -> void:
	get_window().content_scale_factor = maxf(1.0, DisplayServer.screen_get_dpi() / UiStyle.EYE_BASE_DPI)
	get_tree().quit_on_go_back = false  # 返回键自己管（见 _notification）：Godot 默认是按了就退出
	theme = UiStyle.build_theme()
	theme.default_font_size = UiStyle.EYE_FONT_SIZE
	_settings = Settings.load_or_create()
	_home = EyeHome.new()
	add_child(_home)
	_home.go_pressed.connect(_enter)
	_sheet = EyeSettingsSheet.new()
	add_child(_sheet)
	_sheet.saved.connect(_on_save)
	_sheet.fill(_settings.url, _settings.token, _settings.device)
	_home.settings_pressed.connect(_sheet.open)
	_vitals = Vitals.new()
	add_child(_vitals)
	_vitals.received.connect(_show)
	_vitals.lost.connect(func(reason: String) -> void:
		print("[home] 没问到她的状态：%s" % reason)
		_show(Vitals.unreachable(_view)))
	_vitals.picture_ready.connect(func(_name: String) -> void: _show(_view))
	_vitals.configure(_settings.url)
	_vitals.set_active(true)
	_show(_view)
	if _settings.url == "":
		_sheet.open()
	if Updater.installed():  # 发版脚本出的包才检查更新；有新版就下好交给系统的安装界面
		_updater = Updater.new()
		add_child(_updater)
		_updater.downloading.connect(func(fraction: float) -> void: _home.show_update(EyeHome.Update.LOADING, fraction))
		_updater.handed.connect(func() -> void: _home.show_update(EyeHome.Update.READY))
		_updater.finished.connect(_on_update_finished)
		_home.update_pressed.connect(_on_update_pressed)
		get_tree().create_timer(UiStyle.UPDATE_START_DELAY_SECONDS).timeout.connect(
			func() -> void: _updater.check(_settings.url))


func _show(view: Dictionary) -> void:
	_view = view
	var night := Daylight.night()
	# 联系不上：房子用白天那张，摘要页把它和天一起褪灰
	_home.show_summary(view, _vitals.picture(Vitals.picture_name(view["scene"], night and not view["stale"])), night)


## 已经是最新的就收掉贴纸；没成的话，贴纸在（查到过新版）才换成没下成
func _on_update_finished(result: String, _detail: String) -> void:
	if result == Updater.RESULT_LATEST:
		_home.show_update(EyeHome.Update.NONE)
	elif _home.update_state() != EyeHome.Update.NONE:
		_home.show_update(EyeHome.Update.FAILED)


func _on_update_pressed(state: EyeHome.Update) -> void:
	if state == EyeHome.Update.READY:
		_updater.open_again()
	elif state == EyeHome.Update.FAILED:
		_updater.check(_settings.url)


## 进面对面：这时才连身体
func _enter() -> void:
	if _eye != null or _settings.url == "":
		return
	print("[home] 进面对面")
	_vitals.set_active(false)
	_eye = Eye.new()
	_eye.settings = _settings
	_eye.left.connect(_leave)
	add_child(_eye)
	_home.visible = false


## 回摘要页：断开、拆掉那一层
func _leave() -> void:
	if _eye == null:
		return
	_eye.shutdown()
	_eye.queue_free()
	_eye = null
	_home.visible = true
	_vitals.set_active(true)


func _on_save(url: String, token: String, device: String) -> void:
	_settings.url = url
	_settings.token = token
	var cleaned := Settings.clean_device(device)
	if cleaned != "":
		_settings.device = cleaned
	_settings.save()
	_sheet.fill(_settings.url, _settings.token, _settings.device)
	_sheet.close()
	_view = Vitals.blank()
	_show(_view)
	_vitals.configure(_settings.url)


func _notification(what: int) -> void:
	if _vitals == null:
		return
	match what:
		NOTIFICATION_APPLICATION_PAUSED:
			if _eye == null:
				_vitals.set_active(false)
		NOTIFICATION_APPLICATION_RESUMED:
			if _eye == null:
				_vitals.set_active(true)
		NOTIFICATION_WM_GO_BACK_REQUEST:
			# 按一下返回键，这个通知来两次（11-14 真机上看到的）：离上一次处理完这么近的算同一下，不然第一次回了摘要页、第二次就退出了
			if Time.get_ticks_msec() - _back_ms < UiStyle.EYE_BACK_REPEAT_MS:
				return
			if _eye != null:
				if not _eye.back():
					_leave()
			elif not _sheet.close():
				get_tree().quit()
			_back_ms = Time.get_ticks_msec()  # 处理完才记：亮屏那一下要等 root 的命令跑完（约 0.3 秒）
		NOTIFICATION_WM_CLOSE_REQUEST:
			_leave()
			get_tree().quit()
