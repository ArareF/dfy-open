# 全局快捷键助手：由桌宠起成子进程，按下快捷键时把桌宠窗口拉到前台，并往 stdout 写一行 "hotkey"。
# 两种模式：combo 是普通组合键（RegisterHotKey）；double 是连按两次某个修饰键（低级键盘钩子）。
# 父进程退出或被杀后 stdin 关闭，助手跟着退出。
# 参数：桌宠窗口句柄、模式（combo / double）、修饰键位掩码（Alt=1 Ctrl=2 Shift=4 Win=8）、虚拟键码。
param([long]$Hwnd, [string]$Mode, [int]$Mods, [int]$Vk)

Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Threading;

public static class PetHotkey {
    [StructLayout(LayoutKind.Sequential)]
    struct MSG { public IntPtr hwnd; public uint message; public IntPtr wParam; public IntPtr lParam; public uint time; public int x; public int y; }

    delegate IntPtr HookProc(int code, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll", SetLastError = true)] static extern bool RegisterHotKey(IntPtr hWnd, int id, uint mods, uint vk);
    [DllImport("user32.dll", SetLastError = true)] static extern IntPtr SetWindowsHookEx(int id, HookProc proc, IntPtr hMod, uint threadId);
    [DllImport("user32.dll")] static extern IntPtr CallNextHookEx(IntPtr hook, int code, IntPtr wParam, IntPtr lParam);
    [DllImport("kernel32.dll")] static extern IntPtr GetModuleHandle(string name);
    [DllImport("user32.dll")] static extern int GetMessage(out MSG msg, IntPtr hWnd, uint min, uint max);
    [DllImport("user32.dll")] static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr hWnd);

    const uint MOD_NOREPEAT = 0x4000;
    const uint WM_HOTKEY = 0x0312;
    const int WH_KEYBOARD_LL = 13;
    const int WM_KEYDOWN = 0x100, WM_KEYUP = 0x101, WM_SYSKEYDOWN = 0x104, WM_SYSKEYUP = 0x105;
    const byte VK_UNASSIGNED = 0xE8;
    const uint KEYEVENTF_KEYUP = 2;
    const int TAP_MAX_MS = 300;     // 按住超过这么久不算"点一下"
    const int DOUBLE_TAP_MS = 400;  // 两次点按的最大间隔

    static IntPtr target;
    static HookProc hookProc;       // 留住委托，防止被 GC 回收后钩子回调失效
    static int[] family;            // 修饰键的通用 / 左 / 右三个虚拟键码，钩子里收到的是左右键码
    static bool held, dirty;
    static int downAt, lastTapAt, taps;

    public static void Run(long hwnd, string mode, uint mods, uint vk) {
        target = new IntPtr(hwnd);
        if (mode == "double") {
            family = Family((int)vk);
            hookProc = OnKey;
            if (SetWindowsHookEx(WH_KEYBOARD_LL, hookProc, GetModuleHandle(null), 0) == IntPtr.Zero) {
                Console.WriteLine("error " + Marshal.GetLastWin32Error());
                return;
            }
        } else if (!RegisterHotKey(IntPtr.Zero, 1, mods | MOD_NOREPEAT, vk)) {
            Console.WriteLine("error " + Marshal.GetLastWin32Error());
            return;
        }
        Console.WriteLine("ready");
        // 不用 Process.HasExited 判断父进程：某些权限环境下打开父进程句柄会被拒绝访问
        Thread watcher = new Thread(() => {
            try { while (Console.In.ReadLine() != null) { } } catch (Exception) { }
            Environment.Exit(0);
        });
        watcher.IsBackground = true;
        watcher.Start();
        // 低级钩子要求本线程及时取消息，所以用阻塞的 GetMessage，不能 Sleep 轮询
        MSG msg;
        while (GetMessage(out msg, IntPtr.Zero, 0, 0) > 0) {
            if (msg.message == WM_HOTKEY) Fire();
        }
    }

    static int[] Family(int vk) {
        if (vk == 0x11) return new int[] { 0x11, 0xA2, 0xA3 };  // Ctrl
        if (vk == 0x10) return new int[] { 0x10, 0xA0, 0xA1 };  // Shift
        if (vk == 0x12) return new int[] { 0x12, 0xA4, 0xA5 };  // Alt
        return new int[] { vk };
    }

    // 只看不拦：按键照常传给其他程序
    static IntPtr OnKey(int code, IntPtr wParam, IntPtr lParam) {
        if (code >= 0) {
            int vk = Marshal.ReadInt32(lParam);
            int msg = wParam.ToInt32();
            bool isTarget = Array.IndexOf(family, vk) >= 0;
            int now = Environment.TickCount;
            if (msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN) {
                if (!isTarget) { dirty = true; taps = 0; }           // 夹了别的键（Ctrl+C 之类）就作废
                else if (!held) { held = true; dirty = false; downAt = now; }  // 按住时的自动重复不算新按下
            } else if ((msg == WM_KEYUP || msg == WM_SYSKEYUP) && isTarget && held) {
                held = false;
                if (dirty || now - downAt > TAP_MAX_MS) { taps = 0; }
                else if (taps == 1 && now - lastTapAt <= DOUBLE_TAP_MS) { taps = 0; Fire(); }
                else { taps = 1; lastTapAt = now; }
            }
        }
        return CallNextHookEx(IntPtr.Zero, code, wParam, lParam);
    }

    // 助手不是前台进程，直接 SetForegroundWindow 会被系统拒绝。系统允许"刚收到输入的进程"切前台，
    // 所以先注入一个未分配键码的抬起事件（对任何程序都无意义），再切
    static void Fire() {
        keybd_event(VK_UNASSIGNED, 0, KEYEVENTF_KEYUP, UIntPtr.Zero);
        bool ok = SetForegroundWindow(target);
        Console.WriteLine(ok ? "hotkey" : "hotkey nofocus");
    }
}
'@

[PetHotkey]::Run($Hwnd, $Mode, $Mods, $Vk)
