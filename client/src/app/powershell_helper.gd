class_name PowershellHelper
## 跑 PowerShell 脚本（Godot 够不到的系统接口都走它）：spawn 起常驻的子进程。


## 返回 OS.execute_with_pipe 的结果（pid、stdio），起不来返回空字典
static func spawn(res_path: String, args: Array) -> Dictionary:
	var full_args := _args(res_path, args)
	if full_args.is_empty():
		return {}
	var proc := OS.execute_with_pipe("powershell", full_args)
	if proc.is_empty():
		push_error("[helper] 启动 %s 失败" % res_path)
	return proc


static func _args(res_path: String, args: Array) -> Array:
	# 导出后 res:// 在 pck 里，PowerShell 读不到，先拷到 user://
	var user_path := "user://" + res_path.get_file()
	var script := FileAccess.get_file_as_string(res_path)
	var f := FileAccess.open(user_path, FileAccess.WRITE)
	if script == "" or f == null:
		push_error("[helper] 准备助手脚本 %s 失败：%s" % [res_path, error_string(FileAccess.get_open_error())])
		return []
	# Windows PowerShell 5.1 读无 BOM 的脚本按系统 ANSI 编码（日文系统是 CP932）解码，
	# 中文注释会被错解并吞掉换行；写上 UTF-8 BOM 让它按 UTF-8 读
	f.store_string(String.chr(0xFEFF) + script)
	f.close()
	var full_args := ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
		ProjectSettings.globalize_path(user_path)]
	full_args.append_array(args)
	return full_args
