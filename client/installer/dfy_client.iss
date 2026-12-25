; 桌宠客户端的安装包（11-08，Inno Setup 6）。由 scripts/release_client.py 调 ISCC 打：
;   ISCC /DAppVersion=<版本> /DSourceDir=<导出目录> /O<输出目录> dfy_client.iss
; 装到用户目录（不要管理员权限），客户端检查更新时下新的安装包、带 /VERYSILENT 静默装，装完把它重新打开。
; Inno Setup 没有官方的简体中文界面，向导按钮是英文，选项是中文。

#ifndef AppVersion
  #error 要 /DAppVersion=版本号
#endif
#ifndef SourceDir
  #error 要 /DSourceDir=导出目录（dfy_client.exe、dfy_client.pck、p2l_godot.dll、version.txt、ears\ 所在）
#endif

#define AppName "dfy_client"
#define AppExe "dfy_client.exe"

[Setup]
; AppId 认的是"同一个软件"：改了就装成两份，别动
AppId={{A20765EC-9EE7-4B4D-B72F-1F8360C8CD9D}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename={#AppName}-setup-{#AppVersion}
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; 更新时它多半还开着：静默安装自己把它关掉，装完由下面 [Run] 的第二条重开
CloseApplications=force
RestartApplications=no

[Tasks]
Name: autostart; Description: "开机自动启动"
Name: desktopicon; Description: "在桌面放一个快捷方式"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

; 耳朵的环境是装好以后它自己装的（第 2 步起只有 numpy、pyaudiowpatch，几十 MB），不是安装包装的：卸载时一起删
; 11-09 以前的版本让 uv 把 Python 下到 ears\.python，里面的目录联接有的电脑走不了：换成安装包带的 ears\python，旧的删掉
[InstallDelete]
Type: filesandordirs; Name: "{app}\ears\.python"
; 第 2 步起本机不再听写：以前下的听写模型（ears\.models，约 1.6GB）删掉；环境里多出来的包下次 uv sync 时自己清
Type: filesandordirs; Name: "{app}\ears\.models"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\ears"

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: autostart

[Run]
; 手动装：最后一页勾着"现在启动"；静默装（检查更新）：装完直接重开
Filename: "{app}\{#AppExe}"; Description: "现在启动"; Flags: nowait postinstall skipifsilent
; 重开要 runasoriginaluser（11-09）：安装包开着 RedirectionGuard，它起的子进程会继承（postinstall 的不会），
; 客户端再起的 uv 就走不了自己建的目录联接（os error 448），耳朵装不上
Filename: "{app}\{#AppExe}"; Flags: nowait runasoriginaluser; Check: WizardSilent
