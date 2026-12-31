; 电脑端的安装程序（Inno Setup 6），由 build.py 调。装到用户自己的目录，不要管理员权限。
; 只管头一次装；以后的新版由客户端自己换文件。向导按钮是英文，Inno Setup 没带中文界面。
[Setup]
; 认的是"同一个软件"，改了就会装成两份
AppId={{B1D6A3F2-0C7E-4E0B-8A55-6F2E9D41C7A8}
AppName=dfy
AppVersion={#AppVersion}
AppVerName=dfy
DefaultDirName={localappdata}\Programs\winter
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=dist
OutputBaseFilename=winter-setup-{#AppVersion}
SetupIconFile=build\winter.ico
UninstallDisplayIcon={app}\winter.ico
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
WizardStyle=modern
CloseApplications=force
RestartApplications=no

[Tasks]
Name: desktopicon; Description: "在桌面放一个图标"
Name: autostart; Description: "开机自动打开"; Flags: unchecked

[Files]
Source: "dist\winter\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs
Source: "build\winter.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\dfy"; Filename: "{app}\winter.exe"; IconFilename: "{app}\winter.ico"
Name: "{userdesktop}\dfy"; Filename: "{app}\winter.exe"; IconFilename: "{app}\winter.ico"; Tasks: desktopicon
Name: "{userstartup}\dfy"; Filename: "{app}\winter.exe"; IconFilename: "{app}\winter.ico"; Tasks: autostart

[Run]
Filename: "{app}\winter.exe"; Description: "现在打开"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
