# client —— 桌宠客户端

> 公开版说明：文中提到的界面设计稿、施工计划和美术仓库没有公开；"线上""他定的"指的是原项目里的事。

dfy 是跑在家用服务器上的 AI（"身体"），这个 Godot 工程是她在 Windows 电脑上的形体和感官：画形象、出气泡和她的声音、收他打的字、亮"我在"，面对面时照两头的开关给她看屏幕、听声音。**客户端不做任何决定**，表情、动作、说什么全听身体的（闲着时的待机动画除外）。

## 文档索引

| 要找什么 | 看哪里 |
| --- | --- |
| 与身体的协议（消息格式、连接、必须有的画面） | `../docs/桌宠客户端交接.md`（唯一一份；改协议时两边在同一个提交里改） |
| 模块划分、数据流、目录职责 | `docs/架构.md` |
| 形象包结构、manifest 格式、素材命名与导出规则 | `docs/素材规范.md` |
| 联调和边界检查 | `../scripts/pet_probe.py`（说明在交接文档"联调"一节） |
| 出图、拆层、导出绑定，手动发消息看素材的假身体 | 美术仓库（没有公开） |

## 技术栈

- Godot 4.7.2（标准版，GDScript），下面的命令都假设它在 PATH 里。渲染器用 GL Compatibility（透明窗口更稳）。
- 形象层通过驱动抽象，现在有帧动画和 psd2live 绑定两种驱动。

## 发布（安装包和更新）

- `.venv/Scripts/python scripts/release_client.py`（在 dfy 根目录）：导出 → Inno Setup 打安装包 → 传到服务器的发布目录；各台电脑上装好的客户端启动时（或右键菜单"检查更新"）自己装上。`--no-upload` 只出包，client/ 有没提交的改动时要加 `--dirty` 才发。要 Godot 4.7.2 的 Windows 导出模板（`%APPDATA%\Godot\export_templates\4.7.2.stable`）和 Inno Setup 6（winget 的 `JRSoftware.InnoSetup`）。
- 第一次装：在那台电脑的浏览器里打开 `https://<机器名>/client/latest.json` 看安装包叫什么，再下 `https://<机器名>/client/<那个文件名>` 双击（或者拷 `build/client-setup/` 里的）。没签名，SmartScreen 会拦一下，点"详细信息 → 仍要运行"。同一台电脑上别同时开装好的和从工程目录跑的：设备名一样，会互相顶掉。
- 装好的版本的耳朵（桌面上的麦克风和电脑里的声音都从它录、不在本机听写；它没装好时桌面没有麦克风）：安装包带耳朵的工程文件、`uv.exe` 和一份 Python（放在 `ears\`，Python 是出包时本机 uv 装的），第一次要听时它自己在后台 `uv sync`（numpy、pyaudiowpatch、livekit，几十 MB，装进 `ears\.venv`，她头顶挂"在装耳朵"；不让 uv 自己下 Python：它建的目录联接有的电脑走不了，os error 448）；更新换了 `uv.lock` 会重装。不要显卡。卸载时整个 `ears\` 一起删。

## 手机端（安卓）

- 同一个工程的安卓导出，没有形象，分两层（根是 `src/eye/phone.gd`）。打开先到摘要页（`src/eye/home.gd`）：只看她的状态（在干什么、三根指针、今天花的钱、出没出事），数据直接要服务器监视器网页用的那一份（`src/net/vitals.gd`），不连她。点底下的按钮进面对面（`src/eye/eye.gd`）才连身体、才算他在这台，返回就断开；每次进去只有字，画面、麦克风、她的声音三样都关着，要哪样拨哪样，跟着手机横竖摆。样子按 `../docs/新框架/手机端入口设计稿.html`，说明在 `docs/架构.md` 的 eye 一段。相机在 `src/senses/camera_sense.gd`，麦克风在 `src/senses/mic_sense.gd`（两端共用；安卓上声音取自系统的录音 `src/senses/mic_android.gd`，不走 Godot 的麦克风：它在安卓上开久了会崩），通话时送什么由 `src/senses/picker.gd` 挑（两端共用）。
- 按住输入框说话：面对面里长按输入框，系统的听写边听边出字，松手整句发给她（`src/senses/dictation.gd`，接线在 `src/eye/eye.gd`，说明在 `docs/架构.md` 的 eye 一段）。只在真机上试得了：有的手机系统日志是关着的，要看日志先在工程设置里开文件日志，再 `adb shell run-as local.dfy.eye cat files/logs/godot.log`。
- 她的话在手机上出来：字排进消息里，语音到了自动放（`src/eye/voice_out.gd`），放完回 `spoken`、他插话时没放的回 `dropped`（只回身体的 `hush`；退到后台、退出时没放的不回。规矩在和桌面共用的嘴 `src/app/mouth.gd`，`src/eye/eye.gd` 是手机的出口），他关了她的声音时只出字、标一个划掉的小喇叭，从喇叭放的时候麦克风不收。协议见交接文档。不想经过她时，联调用 `../scripts/eye_standin.py` 顶替身体（单用它走不到面对面：摘要页够不着监视器时"面对面"点不动，顶替的身体不给摘要那份数据；它让她到这台、开通话，假装答手机要问的判断；她的话、走开、框一块从另一个终端塞，用法在脚本开头；Godot 导出时会重启 adb，`adb reverse` 要在装完包以后再设一次；手机经 `adb reverse` 连本机，改手机的地址前先备份它的 `settings.cfg`：`adb shell run-as local.dfy.eye cp files/settings.cfg files/settings.cfg.prod`）。
- 熄屏和小窗：点月亮熄屏省电（`src/eye/screen_rest.gd`，应用留在前台，她照常看、听、说；有 root 的手机连面板的电一起断，要在 KernelSU / Magisk 里给这个应用授权；亮回来点屏幕或按音量键）；摄像头开着时切去别的应用缩成小窗接着拍（安卓的画中画）。真锁屏以后还是不拍。说明在 `docs/架构.md` 的 eye 一段。
- 出调试包（在 dfy 根目录）：`Godot_v4.7.2-stable_win64_console.exe --headless --path client --export-debug "Android" <dfy 根目录的绝对路径>\build\client-android\dfy_client_eye.apk`，再 `adb install -r build/client-android/dfy_client_eye.apk`。这样出的包不检查更新（包里没有版本号），联调用。要 4.7.2 的安卓导出模板（`android_debug.apk`、`android_release.apk`、`android_source.zip` 放进 `%APPDATA%\Godot\export_templates\4.7.2.stable`），安卓 SDK 和 JDK 17 的位置配在 Godot 的编辑器设置里。
- 发版和更新：`.venv/Scripts/python scripts/release_client.py --only phone`（不写 `--only` 就桌面、手机都发）出带版本号的调试包（`build/client-android/dfy_client_eye-<版本>.apk`）并传到服务器。手机上装着这种包时，启动 10 秒后自己查一次，有新版就下好、叫出系统的安装界面，他点一下"更新"；下的过程摘要页右上角有一颗贴纸跟着（样子见入口设计稿第 3 节）。第一次（或手机上是手动导出的包）要 `adb install -r` 那个带版本号的 apk。签名是这台电脑上 Godot 的调试签名（`%APPDATA%\Godot\keystores\debug.keystore`），它没了或换电脑发版，手机上要卸掉重装一次。
- 第一次打开时设置那张纸自己升起来，填身体的地址、令牌、设备名（存在手机本机）；以后从摘要页右上角的齿轮进。手机要连着 Tailscale。
- 只在安卓真机上验过（两台）。相机给得出的尺寸启动时打在日志里（`adb logcat -s godot`）；挑最接近 `UiStyle.CAMERA_TARGET_SIZE` 的：4:3 的 1440×1080（整块传感器的视野；后摄有这个尺寸）。

## 开发时改了马上生效

- 从工程目录跑（`Godot_v4.7.2-stable_win64.exe --path client`）的客户端自己盯着改动：改了代码、素材、设置文件，过一两秒自己重启（她在这台、通话开着都接得上，身体不会以为他走开了）。脚本有语法错就不重启，错误在 `user://logs/godot.log`（`%APPDATA%\Godot\app_userdata\dfy_client\logs\`）。装好的版本没有这个。
- 手动跑 `--check-only`、`--import` 时加 `--log-file` 指到别处，不然会轮换掉正在跑的客户端的日志。
- 改设置直接改 `%APPDATA%\Godot\app_userdata\dfy_client\settings.cfg`，它会自己重启读进去。

## 检查

- `.venv/Scripts/python -m pytest tests/test_client_contract.py`（在 dfy 根目录）：形象包过身体真正的 `hello` 校验、素材文件都在、协议常量两边一致、活动名身体发得出来；这台电脑上有 Godot（console 版，位置用 `DFY_GODOT` 指）时，还无界面跑客户端切的段交给身体真正的校验（见下面声音那条）。
- 桌面（不起界面，在 `client/` 里跑；第四条真起一次窗口清单助手、取这台电脑上真的窗口）：
  - `Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/presence_test.gd`（"我在"判定）
  - `Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/screen_sampler_test.gd`（通话时截屏的规矩：开关、名单查谁、涂黑、她框的一块换算到屏上；喂假的清单和图）
  - `Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/mouth_test.gd`（她的话怎么放：spoken / dropped、语音放完才算、关了她的声音只出字；喂假的语音、不出声）
  - `Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/window_helper_test.gd`（窗口清单助手：回包只有位置和 front 不带名字、名单程序的窗口一个不落（另开几个屏外的假窗口：工具窗口、置顶不抢焦点的、半透明的、没标题的）、裁到给的那块里、坏请求退出；不打印标题和进程名）
- 耳朵（桌面上录电脑里放出来的声音和消过回声的麦克风，排除客户端自己，只录、按音量切段，写字在身体那边；按进程排除录不录得到、排不排得掉，真放视频的试验是 `build/proc_loopback_trial.py`，回声消除的试验在 `build/aec-neural/`，都不进仓库）：`cd ears && uv sync` 装环境（numpy、pyaudiowpatch、livekit），不进仓库。录音之外的部分（降采样、分块、两路各开各关、编码、消回声）：在 dfy 根目录 `uv run --directory client/ears --with pytest pytest test_ears.py -p no:cacheprovider`（消回声要 livekit，dfy 的环境里没有）；Godot 这头切段、名单程序出声那段不要、旧进程迟到的不认、麦克风的小块只交给开着的 `MicEars`（拿只睡觉的 PowerShell 顶替子进程，不碰声音）：`Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/ears_test.gd`。
- 声音切段的规矩、切出的段过身体的校验：`tests/test_client_contract.py` 里跑 `tests/mic_segments.gd`（不开麦克风）。通话时挑什么送：`Godot_v4.7.2-stable_win64_console.exe --headless --path . --script tests/picker_test.gd`（假的连接照剧本回）；麦克风活没活着：`tests/mic_test.gd`（喂假的采样数；最后看桌面的来源：耳朵交来的小块取得到，关了再开、换一个新的 `MicSense` 都接得上，不起子进程）。
- 手机端的界面长什么样（不上真机，要开窗口、不能 `--headless`）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 720x1280 --script tests/eye_shots.gd -- <输出目录>`，摘要页和面对面的各种情形各存一张 PNG，对着设计稿看。
- 桌面上她头顶那条小牌子几种情形（在录、在等、没成；要开窗口）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 360x420 --script tests/marks_shots.gd -- <输出目录>`，存一张 PNG。
- 桌面上她不在时的小房子、立牌、屋里长什么样（要开窗口）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 1280x560 --script tests/house_shots.gd -- <输出目录>`，存四张 PNG（屋里白天、夜里各一张）。
- 桌面上她贴着左右边时探头还是靠墙、靠墙画哪张（要开窗口）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 900x640 --script tests/lean_shots.gd -- <输出目录>`，七种情形各存一张 PNG，画错了退出码是 1。
- 桌面上她和身旁的聊天列（站在右下、贴着屏幕上边倒挂两种；要开窗口）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 900x640 --script tests/desk_shots.gd -- <输出目录> [聊天列大小]`，浅色、深色桌面各存两张 PNG，对着聊天列设计稿看。
- 她的几个样子、房子、屋里按真画的大小排一排比大小（要开窗口）：`Godot_v4.7.2-stable_win64_console.exe --path . --resolution 1800x560 --script tests/size_shots.gd -- <输出目录> [形象大小]`，存一张 PNG。
- 新克隆或换了位置先导入一次：`Godot_v4.7.2-stable_win64_console.exe --headless --path client --import`。

## 单一事实来源

| 内容 | 位置 |
| --- | --- |
| UI 颜色、尺寸、字号、间距 | `src/ui/theme/`（Godot Theme 资源 + 常量脚本），场景和脚本里不写死 |
| 动作名单（hello 里的四类动作）及其素材映射 | 形象包的 `assets/characters/<包名>/manifest.json`；`hello` 由它生成 |
| 协议里的消息类型、字段名、拒绝原因等常量 | `src/net/` 下的协议常量脚本 |
| 本机设置（地址、令牌、他那头的开关、不截名单、选哪个形象包） | `user://settings.cfg`，样例 `config/settings.example.cfg`；令牌和地址不进仓库 |

## 约定

- 文件和文件夹名用小写下划线 ASCII；中文只出现在 manifest 的 `name` / `about` 和显示文本里。
- 场景（`.tscn`）和它的脚本放在同一个模块文件夹里，按功能分，不按文件类型分。
