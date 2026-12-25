# 窗口清单助手：只为护隐私干活。通话里画面那一路开着时由 ScreenSampler 起成子进程，常驻。只经 PowershellHelper 起
# （它拷到 user:// 时给脚本加上 UTF-8 BOM；手动跑要先给文件加上 BOM，不然 Windows PowerShell 5.1 按系统代码页读，
# 中文注释会被错解、吞掉换行）。
# 起来后往 stdout 写一行 "ready"，之后每从 stdin 读到一行请求就往 stdout 写一行 JSON 回包（UTF-8，单行）。
# 请求（Godot 写的一行 JSON，键的先后不管）：{"screen":[x,y,w,h],"blocklist":["QQ","WeChat.exe"]}
#   screen 是她所在那块屏（Godot 的 screen_get_position / screen_get_size，原点和这里一样）；
#   blocklist 是不截的程序名单（进程名，不分大小写、.exe 可写可不写）；没有这个键当名单是空的。
# 回包：{"windows":[{"rect":[x,y,w,h],"listed":true},…],"front":"clear","ms":1.8}
#   这一次取的时候出了错（请求本身读得懂）：回 {"error":"异常类型 说明","windows":[]}，接着等下一行（Godot 当这次取样失败）。
# 名单是空的：windows 是空的、front 是 clear，什么都不查。名单不空时：
# - 一个窗口算不算名单程序的（listed）：画它的是名单里的程序。按进程认，拿不准的算是：
#   - 窗口自己的进程，或者嵌在它里面的子窗口的进程在名单里（商店应用的外框归 ApplicationFrameHost，里面才是应用自己）；
#   - 程序卡住时系统换上的替身窗口（里面是它最后一帧），算它替的那个程序的（HungWindowFromGhostWindow）；
#   - 取不到进程名（别的用户、SYSTEM 的进程）的算是。
# - front：名单要查的那个窗口是不是名单程序的："listed" 是，"clear" 不是，"unknown" 是找不到它（没有前台窗口；
#   前台是桌宠自己、底下又找不到普通窗口）。要查的是前台窗口（GetForegroundWindow）；前台是桌宠自己的进程（按进程号比，
#   同名的 Godot 编辑器不算）时，查它底下那个（他刚在输入框打完字）：按 GW_HWNDNEXT 往下找第一个看得见的普通窗口
#   （跳过桌宠自己、隐藏的、最小化的、置顶的、工具窗口、被系统藏起来的、没有面积的）。
# - windows：和这块屏相交的窗口，按叠放顺序从上到下，只有位置，不带进程名、标题。Godot 拿它涂黑：名单程序的窗口
#   减去叠在它上面、挡得住它的窗口，剩下的涂黑。不设上限。只有两种：
#   - listed 为真：名单程序的窗口，看得见的一个不落：工具窗口、置顶不抢焦点的（通知、悬浮小窗、预览框）、标题空的、
#     点击穿透的、半透明的、挂在桌面层里的都算。只跳过画不出东西的：桌宠自己的、隐藏的、最小化的、被系统藏起来的
#     （cloaked，比如别的虚拟桌面上的）、分层并且整个透明的（alpha 为 0）、没有面积的。位置取整个窗口
#     （GetWindowRect 和 DWM 扩展边框合起来，含看不见的拖拽边），宁可多涂一点。
#   - listed 为假：别的程序的、肯定把底下整个盖住的普通窗口（Covers）。拿不准的一律当挡不住：底下名单程序的窗口多涂
#     一点，不少涂。挡得住的只算看得见的边框（DWM 的扩展边框），四边再往里缩一个圆角（Win11 的窗口角是圆的，
#     角上透得出底下）。排在最下面那个名单窗口后面的不列（挡不住什么），所以名单程序在这块屏上没有窗口时 windows 是空的。
#   - 名单程序有个看得见的窗口取不到位置：这一次当出错（回 error），不截。
# - rect：[左, 上, 宽, 高]，裁到这块屏里；仍是虚拟桌面的物理像素，换算成截图里的像素由 Godot 做。
# - ms：这次取用了多少毫秒。
# 数字一律按 InvariantCulture 写（负坐标真会出现，有的区域设置负号不是 "-"）。
# 坐标都是物理像素，原点是所有屏合起来的左上角（和 Godot 的 DisplayServer 一样；主屏不在最左上时，
# 和 Windows 的屏幕坐标差这个偏移）。一起来就把进程设成 per-monitor DPI aware（v2）：进程已经被设过时设不上，
# 照实写到 stderr、退回只设这个线程，不退出；早于 Win10 1703 的系统没有 SetProcessDpiAwarenessContext，
# 调用时抛 EntryPointNotFoundException，助手写 stderr 后非零退出（这次回 failed）。
# 列屏、列窗口失败（插拔显示器、驱动重置时一时取不到）当这次出错，不回不全的清单。
# stdin 关闭（父进程退出或被杀）就退出。一次取的时候出错不退出：写 stderr 一行（Godot 等助手退出才读 stderr，
# 一直没人读、管道写满会把助手卡住，所以总共只写前 StderrBudget 字节），回一行带 error 的空清单。
# 只有请求行坏到读不了（没有 screen、blocklist 写坏了）、启动时出错才写 stderr 并非零退出：stdout 上只会有 ready 和 JSON 行。
# 参数：桌宠自己的进程号。
param([int]$SelfPid)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;

public static class PetWindows {
    [StructLayout(LayoutKind.Sequential)]
    struct RECT { public int Left, Top, Right, Bottom; }

    delegate bool EnumWindowsProc(IntPtr h, IntPtr lParam);
    delegate bool MonitorEnumProc(IntPtr monitor, IntPtr hdc, ref RECT rect, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumWindowsProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr parent, EnumWindowsProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc proc, IntPtr lParam);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern bool IsWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern int GetWindowRgnBox(IntPtr h, out RECT r);
    [DllImport("user32.dll")] static extern bool GetLayeredWindowAttributes(IntPtr h, out uint key, out byte alpha, out uint flags);
    [DllImport("user32.dll")] static extern bool GetWindowDisplayAffinity(IntPtr h, out uint affinity);
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr HungWindowFromGhostWindow(IntPtr ghost);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtrW")] static extern IntPtr GetWindowLongPtr(IntPtr h, int index);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int value, int size);
    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int attr, out RECT value, int size);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr h, uint flags, StringBuilder name, ref int size);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);

    const int GWL_EXSTYLE = -20, DWMWA_EXTENDED_FRAME_BOUNDS = 9, DWMWA_CLOAKED = 14;
    const long WS_EX_TOPMOST = 0x8, WS_EX_TRANSPARENT = 0x20, WS_EX_TOOLWINDOW = 0x80, WS_EX_APPWINDOW = 0x40000,
        WS_EX_LAYERED = 0x80000, WS_EX_NOREDIRECTIONBITMAP = 0x200000, WS_EX_NOACTIVATE = 0x8000000;
    const uint LWA_COLORKEY = 0x1, LWA_ALPHA = 0x2;
    const uint GW_HWNDNEXT = 2;
    const uint PROCESS_QUERY_LIMITED_INFORMATION = 0x1000;
    const int CornerAt96 = 8;  // Win11 普通窗口的圆角半径（96 DPI 时几个像素），挡得住的四边往里缩这么多
    const uint DpiUnknown = 288;  // 取不到窗口的 DPI 时按 300% 算圆角：宁可多涂
    // stderr 在助手退出前没人读（Godot 读完 stdout 才读它），管道缓冲只有几 KB：跑着时总共只写这么多字节，免得写满卡住
    const int StderrBudget = 2048;
    const int ErrorTextMax = 200;  // 一条报错最多留几个字
    static readonly IntPtr PER_MONITOR_AWARE_V2 = new IntPtr(-4);
    static readonly CultureInfo Inv = CultureInfo.InvariantCulture;
    static readonly Regex ScreenField = new Regex(@"""screen""\s*:\s*\[\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*,\s*([-+0-9.eE]+)\s*\]");
    static readonly Regex ListField = new Regex(@"""blocklist""\s*:\s*\[");

    class Win { public RECT Rect; public bool Listed; }

    static Stream stdout, stderr;
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    static int stderrLeft = StderrBudget;

    public static void Run(uint self) {
        stdout = Console.OpenStandardOutput();
        stderr = Console.OpenStandardError();
        try {
            SetDpi();
            WriteLine(stdout, "ready");
            // 请求也按 UTF-8 读，不经 Console.In：它按系统代码页解码，非 ASCII 的请求（中文的进程名）会把换行吞掉、一直等下去
            StreamReader input = new StreamReader(Console.OpenStandardInput(), Utf8);
            string line;
            while ((line = input.ReadLine()) != null) {
                Stopwatch watch = Stopwatch.StartNew();
                RECT screen;
                HashSet<string> names;
                Parse(line, out screen, out names);  // 读不了就抛到外面，退出
                string reply;
                try {
                    reply = Snapshot(self, screen, names, watch);
                } catch (Exception e) {  // 这一次没取成：报一行，接着服务下一行
                    string text = Describe(e);
                    Complain(text);
                    reply = "{\"error\":" + Quote(text) + ",\"windows\":[]}";
                }
                WriteLine(stdout, reply);
            }
        } catch (Exception e) {
            WriteLine(stderr, "window_helper: " + Describe(e));
            Environment.Exit(1);
        }
    }

    static string Describe(Exception e) {
        string text = e.GetType().Name + " " + e.Message.Replace("\r", " ").Replace("\n", " ");
        return text.Length > ErrorTextMax ? text.Substring(0, ErrorTextMax) : text;
    }

    // 跑着时往 stderr 写一行：超过 StderrBudget 的不写了
    static void Complain(string text) {
        byte[] bytes = Utf8.GetBytes("window_helper: " + text + "\n");
        if (bytes.Length > stderrLeft) return;
        stderrLeft -= bytes.Length;
        stderr.Write(bytes, 0, bytes.Length);
        stderr.Flush();
    }

    // 编码自己定（UTF-8、不带 BOM、只换 \n），不经 Console.Out：它按系统代码页编码
    static void WriteLine(Stream to, string text) {
        byte[] bytes = Utf8.GetBytes(text + "\n");
        to.Write(bytes, 0, bytes.Length);
        to.Flush();
    }

    static void SetDpi() {
        if (SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)) return;
        int error = Marshal.GetLastWin32Error();
        bool thread = SetThreadDpiAwarenessContext(PER_MONITOR_AWARE_V2) != IntPtr.Zero;
        Complain("进程设不上 per-monitor DPI aware（错误码 " + N(error) + "），"
            + (thread ? "改成只设这个线程" : "线程也设不上，缩放过的屏上坐标可能是逻辑像素"));
    }

    // 请求：screen 四个数（Godot 写的是整数，带小数的四舍五入），blocklist 可以没有。认不出就抛（写 stderr、退出）；
    // 宽高不是正数（屏幕刚拔掉时 Godot 可能给 0）照常回，清单是空的
    static void Parse(string line, out RECT screen, out HashSet<string> names) {
        Match m = ScreenField.Match(line);
        if (!m.Success) throw new FormatException("请求里没有 screen：" + (line.Length > 80 ? line.Substring(0, 80) : line));
        int[] v = new int[4];
        for (int i = 0; i < 4; i++) {
            v[i] = (int)Math.Round(double.Parse(m.Groups[i + 1].Value, NumberStyles.Float, Inv));
        }
        screen = Make(v[0], v[1], v[0] + v[2], v[1] + v[3]);
        names = new HashSet<string>(StringComparer.Ordinal);
        Match l = ListField.Match(line);
        if (l.Success) ReadNames(line, l.Index + l.Length, names);
    }

    // blocklist 的 [ 后面：一串 JSON 字符串，到 ] 为止。写坏了就抛（名单读不全，不能照常截）
    static void ReadNames(string line, int i, HashSet<string> names) {
        i = Skip(line, i);
        if (i < line.Length && line[i] == ']') return;
        while (true) {
            if (i >= line.Length || line[i] != '"') throw new FormatException("blocklist 里有不是字符串的");
            StringBuilder s = new StringBuilder();
            for (i++; ; ) {
                if (i >= line.Length) throw new FormatException("blocklist 的字符串没有收尾");
                char c = line[i++];
                if (c == '"') break;
                if (c != '\\') { s.Append(c); continue; }
                if (i >= line.Length) throw new FormatException("blocklist 的字符串没有收尾");
                char e = line[i++];
                if (e == 'u') {
                    if (i + 4 > line.Length) throw new FormatException("blocklist 里的 \\u 不全");
                    s.Append((char)int.Parse(line.Substring(i, 4), NumberStyles.AllowHexSpecifier, Inv));
                    i += 4;
                } else if (e == 'n') s.Append('\n');
                else if (e == 't') s.Append('\t');
                else if (e == 'r') s.Append('\r');
                else if (e == 'b') s.Append('\b');
                else if (e == 'f') s.Append('\f');
                else s.Append(e);  // \" \\ \/
            }
            string name = Normal(s.ToString());
            if (name != "") names.Add(name);
            i = Skip(line, i);
            if (i < line.Length && line[i] == ']') return;
            if (i >= line.Length || line[i] != ',') throw new FormatException("blocklist 写坏了");
            i = Skip(line, i + 1);
        }
    }

    static int Skip(string line, int i) {
        while (i < line.Length && char.IsWhiteSpace(line[i])) i++;
        return i;
    }

    // 名单和进程名都这样比：去掉首尾空白、小写、去掉一个 .exe
    static string Normal(string name) {
        string n = name.Trim().ToLowerInvariant();
        return n.EndsWith(".exe", StringComparison.Ordinal) ? n.Substring(0, n.Length - 4) : n;
    }

    static string Snapshot(uint self, RECT request, HashSet<string> names, Stopwatch watch) {
        StringBuilder json = new StringBuilder("{\"windows\":[");
        string front = "clear";
        if (names.Count > 0) {
            List<RECT> monitors = new List<RECT>();
            bool listedMonitors = EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, delegate (IntPtr m, IntPtr hdc, ref RECT r, IntPtr l) {
                monitors.Add(r);
                return true;
            }, IntPtr.Zero);
            if (!listedMonitors || monitors.Count == 0) throw new InvalidOperationException("列不出屏");
            int originX = int.MaxValue, originY = int.MaxValue;
            foreach (RECT m in monitors) {
                originX = Math.Min(originX, m.Left);
                originY = Math.Min(originY, m.Top);
            }
            // 请求的屏是 Godot 的坐标，换成 Windows 的屏幕坐标再算
            RECT screen = Make(request.Left + originX, request.Top + originY, request.Right + originX, request.Bottom + originY);

            Dictionary<uint, string> apps = new Dictionary<uint, string>();
            List<Win> wins = new List<Win>();
            int last = -1;  // 最下面那个名单窗口在 wins 里排第几
            Exception failed = null;  // 列的时候出的错：不让它穿过 user32 往外抛（文档不保证、还漏东西），停下来、出来再抛
            bool listedWindows = EnumWindows(delegate (IntPtr h, IntPtr l) {  // 按叠放顺序从上到下
                try {
                    Win w = Pick(h, self, screen, names, apps);
                    if (w != null) {
                        wins.Add(w);
                        if (w.Listed) last = wins.Count - 1;
                    }
                    return true;  // 一直往下列：EnumWindows 回 false 只会是出错了、或者这里停下了
                } catch (Exception e) {
                    failed = e;
                    return false;
                }
            }, IntPtr.Zero);
            if (failed != null) throw failed;
            if (!listedWindows) throw new InvalidOperationException("列不出窗口");
            for (int i = 0; i <= last; i++) {
                RECT r = wins[i].Rect;
                if (i > 0) json.Append(',');
                json.Append("{\"rect\":[").Append(N(r.Left - originX)).Append(',').Append(N(r.Top - originY))
                    .Append(',').Append(N(r.Right - r.Left)).Append(',').Append(N(r.Bottom - r.Top))
                    .Append("],\"listed\":").Append(wins[i].Listed ? "true" : "false").Append('}');
            }
            front = Front(self, names, apps);
        }
        json.Append("],\"front\":").Append(Quote(front));
        json.Append(",\"ms\":").Append(watch.Elapsed.TotalMilliseconds.ToString("0.0", Inv)).Append('}');
        return json.ToString();
    }

    // 这个窗口进不进清单、算哪一种，规则见文件开头；rect 已经裁到这块屏里。不进返回 null
    static Win Pick(IntPtr h, uint self, RECT screen, HashSet<string> names, Dictionary<uint, string> apps) {
        uint pid;
        GetWindowThreadProcessId(h, out pid);
        if (pid == self || !IsWindowVisible(h) || IsIconic(h)) return null;
        int cloaked;
        if (DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0) return null;
        long ex = GetWindowLongPtr(h, GWL_EXSTYLE).ToInt64();
        uint key = 0, flags = 0;
        byte alpha = 255;
        bool attrs = (ex & WS_EX_LAYERED) != 0 && GetLayeredWindowAttributes(h, out key, out alpha, out flags);
        if (attrs && (flags & LWA_ALPHA) != 0 && alpha == 0) return null;  // 整个透明，画不出东西（逐像素透明的取不到，照收）
        RECT outer;
        if (!GetWindowRect(h, out outer)) {
            if (!IsWindow(h) || !Listed(h, pid, names, apps)) return null;  // 刚关掉；别的程序的取不到就当挡不住
            throw new InvalidOperationException("名单程序有个窗口取不到位置");
        }
        RECT frame;
        bool framed = DwmGetWindowAttribute(h, DWMWA_EXTENDED_FRAME_BOUNDS, out frame, Marshal.SizeOf(typeof(RECT))) == 0;
        Win w = new Win();
        if (!Intersect(framed ? Union(outer, frame) : outer, screen, out w.Rect)) return null;  // 不在这块屏上
        w.Listed = Listed(h, pid, names, apps);
        if (w.Listed) return w;  // 名单程序的：整个窗口，宁可多涂
        if (!Covers(h, ex, attrs, flags, alpha)) return null;
        RECT inner = outer;  // 挡住底下的：只算看得见的边框，四边往里缩一个圆角
        if (framed && !Intersect(outer, frame, out inner)) return null;
        uint dpi = GetDpiForWindow(h);
        int corner = (int)Math.Ceiling(CornerAt96 * (dpi != 0 ? dpi : DpiUnknown) / 96.0);
        inner = Make(inner.Left + corner, inner.Top + corner, inner.Right - corner, inner.Bottom - corner);
        if (!Intersect(inner, screen, out w.Rect)) return null;
        return w;
    }

    // 这个窗口画的是不是名单程序的东西（规则见文件开头）：替身窗口算它替的那个；它自己的进程，或者嵌在它里面的
    // 子窗口的进程在名单里；取不到进程名的算是
    static bool Listed(IntPtr h, uint pid, HashSet<string> names, Dictionary<uint, string> apps) {
        IntPtr hung = HungWindowFromGhostWindow(h);
        if (hung != IntPtr.Zero && hung != h) {
            uint hungPid;
            GetWindowThreadProcessId(hung, out hungPid);
            return Listed(hung, hungPid, names, apps);
        }
        if (Named(pid, names, apps)) return true;
        bool found = false;
        EnumChildWindows(h, delegate (IntPtr c, IntPtr l) {
            uint other;
            GetWindowThreadProcessId(c, out other);
            if (other != pid && other != 0 && Named(other, names, apps)) {
                found = true;
                return false;
            }
            return true;
        }, IntPtr.Zero);
        return found;
    }

    // 这个进程在不在名单里：取不到进程名的算在（拿不准就涂）
    static bool Named(uint pid, HashSet<string> names, Dictionary<uint, string> apps) {
        string app = App(apps, pid);
        return app == "" || names.Contains(app);
    }

    // 别的程序的窗口肯定把底下整个盖住吗：只有普通的、不透明的、实打实画在屏上的才算，拿不准的都当挡不住。
    // 工具窗口、点击穿透的、置顶的（通知、画中画、透明叠加层、输入法候选框这类）、"不抢焦点又没有任务栏按钮"的、
    // 分层的（可能半透明；整个设成不透明的除外）、不经重定向画面的（WS_EX_NOREDIRECTIONBITMAP，DirectComposition
    // 画的、可能带透明通道）、设了不让截的（截图里整个没有它，露出来的是底下）、有窗口区域的（异形窗口，不一定是方的）都不算
    static bool Covers(IntPtr h, long ex, bool attrs, uint flags, byte alpha) {
        if ((ex & (WS_EX_TOOLWINDOW | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOREDIRECTIONBITMAP)) != 0) return false;
        if ((ex & WS_EX_NOACTIVATE) != 0 && (ex & WS_EX_APPWINDOW) == 0) return false;
        if ((ex & WS_EX_LAYERED) != 0 && !(attrs && (flags & LWA_COLORKEY) == 0 && (flags & LWA_ALPHA) != 0 && alpha == 255)) return false;
        uint affinity;
        if (!GetWindowDisplayAffinity(h, out affinity) || affinity != 0) return false;
        RECT box;
        if (GetWindowRgnBox(h, out box) != 0) return false;  // 0 是没有窗口区域
        return true;
    }

    // 名单要查的那个窗口是不是名单程序的：前台窗口；前台是桌宠自己时查它底下那个
    static string Front(uint self, HashSet<string> names, Dictionary<uint, string> apps) {
        IntPtr target = GetForegroundWindow();
        if (target == IntPtr.Zero) return "unknown";
        uint pid;
        GetWindowThreadProcessId(target, out pid);
        if (pid == self) {
            target = Under(target, self);
            if (target == IntPtr.Zero) return "unknown";
            GetWindowThreadProcessId(target, out pid);
        }
        return Listed(target, pid, names, apps) ? "listed" : "clear";
    }

    // 前台是桌宠自己时它底下那个窗口：按叠放顺序往下找第一个看得见的普通窗口；找不到是 IntPtr.Zero
    static IntPtr Under(IntPtr fg, uint self) {
        for (IntPtr h = GetWindow(fg, GW_HWNDNEXT); h != IntPtr.Zero; h = GetWindow(h, GW_HWNDNEXT)) {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pid == self || !IsWindowVisible(h) || IsIconic(h)) continue;
            long ex = GetWindowLongPtr(h, GWL_EXSTYLE).ToInt64();
            if ((ex & WS_EX_TOPMOST) != 0 || (ex & WS_EX_TOOLWINDOW) != 0) continue;
            int cloaked;
            if (DwmGetWindowAttribute(h, DWMWA_CLOAKED, out cloaked, 4) == 0 && cloaked != 0) continue;
            RECT r;
            if (!GetWindowRect(h, out r) || r.Right <= r.Left || r.Bottom <= r.Top) continue;
            return h;
        }
        return IntPtr.Zero;
    }

    static bool Intersect(RECT a, RECT b, out RECT r) {
        r = Make(Math.Max(a.Left, b.Left), Math.Max(a.Top, b.Top), Math.Min(a.Right, b.Right), Math.Min(a.Bottom, b.Bottom));
        return r.Right > r.Left && r.Bottom > r.Top;
    }

    static RECT Union(RECT a, RECT b) {
        return Make(Math.Min(a.Left, b.Left), Math.Min(a.Top, b.Top), Math.Max(a.Right, b.Right), Math.Max(a.Bottom, b.Bottom));
    }

    static RECT Make(int left, int top, int right, int bottom) {
        RECT r = new RECT();
        r.Left = left;
        r.Top = top;
        r.Right = right;
        r.Bottom = bottom;
        return r;
    }

    static string N(long v) {
        return v.ToString(Inv);
    }

    static string App(Dictionary<uint, string> cache, uint pid) {
        string app;
        if (!cache.TryGetValue(pid, out app)) {
            app = AppName(pid);
            cache[pid] = app;
        }
        return app;
    }

    // 进程名：小写、不带 .exe；取不到（别的用户、SYSTEM 的进程）是空串
    static string AppName(uint pid) {
        IntPtr process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, pid);
        if (process == IntPtr.Zero) return "";
        try {
            StringBuilder path = new StringBuilder(1024);
            int size = path.Capacity;
            if (!QueryFullProcessImageName(process, 0, path, ref size)) return "";
            return Normal(Path.GetFileName(path.ToString()));
        } finally {
            CloseHandle(process);
        }
    }

    static string Quote(string s) {
        StringBuilder q = new StringBuilder(s.Length + 2);
        q.Append('"');
        foreach (char c in s) {
            if (c == '"') q.Append("\\\"");
            else if (c == '\\') q.Append("\\\\");
            else if (c == '\n') q.Append("\\n");
            else if (c == '\r') q.Append("\\r");
            else if (c == '\t') q.Append("\\t");
            else if (c < ' ') q.Append("\\u").Append(((int)c).ToString("x4", Inv));
            else q.Append(c);
        }
        return q.Append('"').ToString();
    }
}
'@

[PetWindows]::Run([uint32]$SelfPid)
