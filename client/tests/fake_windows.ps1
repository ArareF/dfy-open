# tests/window_helper_test.gd 用的假窗口：在所有屏左上方的外面开几个小窗口（都不抢焦点、没有标题，他在哪块屏上都看不到），
# 给窗口清单助手认。只经 PowershellHelper 起（它给脚本加 UTF-8 BOM）。参数：最多活几秒（测试没杀掉它时自己退）。
# 开好后往 stdout 写一行 JSON：{"area":[x,y,w,h],"windows":[{"kind":"plain","rect":[x,y,w,h],"listed":true},…]}
#   坐标已换成 Godot 的（原点是所有屏合起来的左上角，同助手）；listed 是名单写这个进程时助手该不该把它列成名单程序的窗口；
#   area 把它们都框进去，测试拿它当"这块屏"问助手（那里没有别的窗口）。
# 之后一直处理窗口消息（不处理的话几秒后系统当它没响应，换成别的进程画的"幽灵窗口"），到时间就退出。
param([int]$LifeSeconds)
$ErrorActionPreference = 'Stop'

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;

public static class PetFakeWindows {
    [StructLayout(LayoutKind.Sequential)]
    struct RECT { public int Left, Top, Right, Bottom; }

    [StructLayout(LayoutKind.Sequential)]
    struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int x, y; }

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct WNDCLASSEX {
        public uint cbSize, style;
        public WndProc lpfnWndProc;
        public int cbClsExtra, cbWndExtra;
        public IntPtr hInstance, hIcon, hCursor, hbrBackground;
        public string lpszMenuName, lpszClassName;
        public IntPtr hIconSm;
    }

    delegate IntPtr WndProc(IntPtr h, uint msg, IntPtr w, IntPtr l);
    delegate bool MonitorEnumProc(IntPtr monitor, IntPtr hdc, ref RECT rect, IntPtr lParam);

    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern IntPtr SetThreadDpiAwarenessContext(IntPtr value);
    [DllImport("user32.dll")] static extern bool EnumDisplayMonitors(IntPtr hdc, IntPtr clip, MonitorEnumProc proc, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern ushort RegisterClassEx(ref WNDCLASSEX wc);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern IntPtr CreateWindowEx(uint ex, string cls, string title, uint style, int x, int y, int w, int h,
        IntPtr parent, IntPtr menu, IntPtr instance, IntPtr param);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr DefWindowProc(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool SetLayeredWindowAttributes(IntPtr h, uint key, byte alpha, uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern bool PeekMessage(out MSG m, IntPtr h, uint min, uint max, uint remove);
    [DllImport("user32.dll")] static extern bool TranslateMessage(ref MSG m);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr DispatchMessage(ref MSG m);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern IntPtr GetModuleHandle(string name);

    const uint WS_POPUP = 0x80000000;
    const uint WS_EX_TOPMOST = 0x8, WS_EX_TRANSPARENT = 0x20, WS_EX_TOOLWINDOW = 0x80, WS_EX_LAYERED = 0x80000,
        WS_EX_NOACTIVATE = 0x8000000;
    const uint LWA_ALPHA = 0x2, PM_REMOVE = 0x1;
    const int SW_SHOWNOACTIVATE = 4;
    const int Away = 2000;   // 离所有屏的左上角多远
    const int Step = 200;    // 一个挨一个隔多远（不重叠）
    const int Pad = 50;      // area 四周多留的

    static readonly WndProc Proc = DefWindowProc;  // 留着引用，别被回收

    // 数字按 InvariantCulture 写（有的区域设置负号不是 "-"）
    static string N(int v) {
        return v.ToString(CultureInfo.InvariantCulture);
    }

    class Fake {
        public string Kind; public uint Ex; public bool Shown; public int Alpha; public bool Listed;
        public Fake(string kind, uint ex, bool shown, int alpha, bool listed) {
            Kind = kind; Ex = ex; Shown = shown; Alpha = alpha; Listed = listed;
        }
    }

    public static void Run(int lifeSeconds) {
        if (!SetProcessDpiAwarenessContext(new IntPtr(-4))) SetThreadDpiAwarenessContext(new IntPtr(-4));  // 尺寸按物理像素
        int originX = int.MaxValue, originY = int.MaxValue;
        EnumDisplayMonitors(IntPtr.Zero, IntPtr.Zero, delegate (IntPtr m, IntPtr hdc, ref RECT r, IntPtr l) {
            originX = Math.Min(originX, r.Left);
            originY = Math.Min(originY, r.Top);
            return true;
        }, IntPtr.Zero);
        if (originX == int.MaxValue) { originX = 0; originY = 0; }

        WNDCLASSEX wc = new WNDCLASSEX();
        wc.cbSize = (uint)Marshal.SizeOf(typeof(WNDCLASSEX));
        wc.lpfnWndProc = Proc;
        wc.hInstance = GetModuleHandle(null);
        wc.lpszClassName = "PetFakeWindow";
        if (RegisterClassEx(ref wc) == 0) throw new Win32Exception(Marshal.GetLastWin32Error());

        List<Fake> fakes = new List<Fake>();
        fakes.Add(new Fake("plain", 0, true, -1, true));                                              // 普通的
        fakes.Add(new Fake("tool", WS_EX_TOOLWINDOW, true, -1, true));                                // 工具窗口
        fakes.Add(new Fake("toast", WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, true, -1, true));  // 通知、悬浮小窗
        fakes.Add(new Fake("glass", WS_EX_LAYERED | WS_EX_TRANSPARENT, true, 128, true));             // 半透明、点击穿透
        fakes.Add(new Fake("clear", WS_EX_LAYERED, true, 0, false));                                  // 整个透明：画不出东西
        fakes.Add(new Fake("hidden", 0, false, -1, false));                                           // 没显示出来

        StringBuilder json = new StringBuilder();
        json.Append("{\"area\":[").Append(N(-Away - Pad)).Append(',').Append(N(-Away - Pad)).Append(',')
            .Append(N(fakes.Count * Step + 2 * Pad)).Append(',').Append(N(Step + 2 * Pad)).Append("],\"windows\":[");
        for (int i = 0; i < fakes.Count; i++) {
            Fake f = fakes[i];
            int x = -Away + i * Step, y = -Away, w = 101 + i * 10, h = 61 + i * 5;  // 宽高各不一样，认得出是哪个
            IntPtr hwnd = CreateWindowEx(f.Ex, "PetFakeWindow", "", WS_POPUP, originX + x, originY + y, w, h,
                IntPtr.Zero, IntPtr.Zero, wc.hInstance, IntPtr.Zero);
            if (hwnd == IntPtr.Zero) throw new Win32Exception(Marshal.GetLastWin32Error());
            if (f.Alpha >= 0) SetLayeredWindowAttributes(hwnd, 0, (byte)f.Alpha, LWA_ALPHA);
            if (f.Shown) ShowWindow(hwnd, SW_SHOWNOACTIVATE);
            if (i > 0) json.Append(',');
            json.Append("{\"kind\":\"").Append(f.Kind).Append("\",\"rect\":[").Append(N(x)).Append(',').Append(N(y)).Append(',')
                .Append(N(w)).Append(',').Append(N(h)).Append("],\"listed\":").Append(f.Listed ? "true" : "false").Append('}');
        }
        json.Append("]}");
        Console.Out.WriteLine(json.ToString());
        Console.Out.Flush();

        Stopwatch alive = Stopwatch.StartNew();
        MSG msg;
        while (alive.Elapsed.TotalSeconds < lifeSeconds) {
            while (PeekMessage(out msg, IntPtr.Zero, 0, 0, PM_REMOVE)) {
                TranslateMessage(ref msg);
                DispatchMessage(ref msg);
            }
            Thread.Sleep(15);
        }
    }
}
'@

[PetFakeWindows]::Run($LifeSeconds)
