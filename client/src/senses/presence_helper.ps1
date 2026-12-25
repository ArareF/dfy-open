# "我在"的系统信号助手：由桌宠起成子进程，每隔一段时间往 stdout 写一行
#   sample <键鼠空闲毫秒> <前台全屏 0/1> <所有输出设备里最大的音量峰值> <正在出声的程序：进程名=峰值，用 | 隔开>
# 只报事实，亮不亮由 presence_sense.gd 判。父进程退出或被杀后 stdin 关闭，助手跟着退出。
# 桌宠自己出的声（她的语音）不算：峰值和出声的程序里都不收它的会话，不然她说话会把"我在"一直撑着亮。
# 参数：采样间隔（毫秒）、桌宠自己的进程号。
param([int]$IntervalMs, [int]$SelfPid)

Add-Type -TypeDefinition @'
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.Runtime.InteropServices;
using System.Threading;

public static class PetPresence {
    [StructLayout(LayoutKind.Sequential)]
    struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }

    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO info);
    [DllImport("kernel32.dll")] static extern uint GetTickCount();
    [DllImport("shell32.dll")] static extern int SHQueryUserNotificationState(out int state);

    const int QUNS_BUSY = 2, QUNS_RUNNING_D3D_FULL_SCREEN = 3, QUNS_PRESENTATION_MODE = 4;
    const int E_RENDER = 0, DEVICE_STATE_ACTIVE = 1, CLSCTX_ALL = 23;

    static bool audioErrorReported;

    static uint self;

    public static void Run(int intervalMs, uint selfPid) {
        // Godot 的管道按 UTF-8 读，进程名和系统报错不能跟着 Windows 的本地代码页走。
        Console.SetOut(new System.IO.StreamWriter(Console.OpenStandardOutput(), new System.Text.UTF8Encoding(false)) {
            AutoFlush = true
        });
        self = selfPid;
        Thread watcher = new Thread(() => {
            try { while (Console.In.ReadLine() != null) { } } catch (Exception) { }
            Environment.Exit(0);
        });
        watcher.IsBackground = true;
        watcher.Start();
        Console.WriteLine("ready");
        while (true) {
            // 小数点固定用 "."：系统区域设置可能把它写成逗号
            List<string> sounding = new List<string>();
            float peak = Peak(sounding);
            Console.WriteLine("sample " + IdleMs() + " " + (Fullscreen() ? 1 : 0) + " "
                + peak.ToString("F4", CultureInfo.InvariantCulture) + " " + string.Join("|", sounding));
            Thread.Sleep(intervalMs);
        }
    }

    static uint IdleMs() {
        LASTINPUTINFO info = new LASTINPUTINFO();
        info.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
        if (!GetLastInputInfo(ref info)) return 0;  // 取不到按"刚动过"，宁可多亮不错熄
        return unchecked(GetTickCount() - info.dwTime);  // 49.7 天回绕，无符号相减仍然对
    }

    static bool Fullscreen() {
        int state;
        if (SHQueryUserNotificationState(out state) != 0) return false;
        return state == QUNS_BUSY || state == QUNS_RUNNING_D3D_FULL_SCREEN || state == QUNS_PRESENTATION_MODE;
    }

    // 每次重新枚举：设备和音频会话随时增减，没有设备时就是 0。sounding 收有声的会话：进程名=峰值（名单不听声音用）。
    // 桌宠自己的会话跳过
    static float Peak(List<string> sounding) {
        float peak = 0f;
        IMMDeviceEnumerator devices = null;
        IMMDeviceCollection list = null;
        try {
            devices = (IMMDeviceEnumerator)new MMDeviceEnumerator();
            Check(devices.EnumAudioEndpoints(E_RENDER, DEVICE_STATE_ACTIVE, out list));
            int deviceCount;
            Check(list.GetCount(out deviceCount));
            for (int d = 0; d < deviceCount; d++) {
                IMMDevice device = null;
                try {
                    Check(list.Item(d, out device));
                    peak = Math.Max(peak, DevicePeak(device, sounding));
                } finally {
                    Release(device);
                }
            }
            audioErrorReported = false;
        } catch (Exception e) {
            if (!audioErrorReported) {  // 只报一次：每次采样都会碰上同样的错
                audioErrorReported = true;
                Console.WriteLine("error audio " + e.GetType().Name + " " + e.Message.Replace("\r", " ").Replace("\n", " "));
            }
        } finally {
            Release(list);
            Release(devices);
        }
        return peak;
    }

    static float DevicePeak(IMMDevice device, List<string> sounding) {
        Guid managerId = typeof(IAudioSessionManager2).GUID;
        object manager = null;
        IAudioSessionEnumerator sessions = null;
        try {
            Check(device.Activate(ref managerId, CLSCTX_ALL, IntPtr.Zero, out manager));
            Check(((IAudioSessionManager2)manager).GetSessionEnumerator(out sessions));
            int count;
            Check(sessions.GetCount(out count));
            float peak = 0f;
            for (int s = 0; s < count; s++) {
                IAudioSessionControl session = null;
                try {
                    Check(sessions.GetSession(s, out session));
                    uint pid;
                    if (((IAudioSessionControl2)session).GetProcessId(out pid) != 0) pid = 0;  // 系统声音的会话没有进程
                    float value;
                    if ((self == 0 || pid != self) && ((IAudioMeterInformation)session).GetPeakValue(out value) == 0 && value > 0f) {
                        peak = Math.Max(peak, value);
                        string name = ProcessName(pid);
                        if (name != "") sounding.Add(name + "=" + value.ToString("F4", CultureInfo.InvariantCulture));
                    }
                } finally {
                    Release(session);
                }
            }
            return peak;
        } finally {
            Release(sessions);
            Release(manager);
        }
    }

    static void Release(object instance) {
        if (instance != null) Marshal.ReleaseComObject(instance);
    }

    static void Check(int hr) { if (hr != 0) Marshal.ThrowExceptionForHR(hr); }

    static string ProcessName(uint pid) {
        if (pid == 0) return "";
        try {
            using (Process process = Process.GetProcessById((int)pid)) {
                return process.ProcessName.Replace(" ", "_").Replace("|", "_").Replace("=", "_");
            }
        }
        catch (Exception) { return ""; }
    }

    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    class MMDeviceEnumerator { }

    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
    }

    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceCollection {
        [PreserveSig] int GetCount(out int count);
        [PreserveSig] int Item(int index, out IMMDevice device);
    }

    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice {
        [PreserveSig] int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object instance);
    }

    [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionManager2 {
        [PreserveSig] int GetAudioSessionControl(IntPtr sessionGuid, int flags, out IntPtr control);
        [PreserveSig] int GetSimpleAudioVolume(IntPtr sessionGuid, int flags, out IntPtr volume);
        [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
    }

    [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionEnumerator {
        [PreserveSig] int GetCount(out int count);
        [PreserveSig] int GetSession(int index, out IAudioSessionControl session);
    }

    // 只用来拿 COM 对象，再转成 IAudioMeterInformation、IAudioSessionControl2，不调它自己的方法
    [ComImport, Guid("F4B1A599-7266-4319-A8CA-E70ACB11E8CD"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionControl { }

    // 前 9 个是 IAudioSessionControl 的方法，只为占住虚表的位置（不调）；要的是 GetProcessId
    [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionControl2 {
        [PreserveSig] int GetState(out int state);
        [PreserveSig] int GetDisplayName(out IntPtr name);
        [PreserveSig] int SetDisplayName(IntPtr name, IntPtr context);
        [PreserveSig] int GetIconPath(out IntPtr path);
        [PreserveSig] int SetIconPath(IntPtr path, IntPtr context);
        [PreserveSig] int GetGroupingParam(out Guid param);
        [PreserveSig] int SetGroupingParam(IntPtr param, IntPtr context);
        [PreserveSig] int RegisterAudioSessionNotification(IntPtr client);
        [PreserveSig] int UnregisterAudioSessionNotification(IntPtr client);
        [PreserveSig] int GetSessionIdentifier(out IntPtr id);
        [PreserveSig] int GetSessionInstanceIdentifier(out IntPtr id);
        [PreserveSig] int GetProcessId(out uint pid);
    }

    [ComImport, Guid("C02216F6-8C67-4B5B-9D00-D008E73E0064"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioMeterInformation {
        [PreserveSig] int GetPeakValue(out float peak);
    }
}
'@

[PetPresence]::Run($IntervalMs, [uint32]$SelfPid)
