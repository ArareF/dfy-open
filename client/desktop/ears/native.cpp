// Windows 边界：给本机消回声的麦克风和播放参照、排除客户端进程树的回环、播放状态、连按两次 Ctrl。
#include <windows.h>
#include <audioclient.h>
#include <audioclientactivationparams.h>
#include <initguid.h>
#include <mmdeviceapi.h>
#include <functiondiscoverykeys_devpkey.h>
#include <audiopolicy.h>
#include <endpointvolume.h>
#include <deque>
#include <propsys.h>
#include <wrl.h>
#include <io.h>
#include <fcntl.h>
#include <cstdio>
#include <vector>
#include <string>

using namespace Microsoft::WRL;

void check(HRESULT hr) {
    if (FAILED(hr)) {
        fprintf(stderr, "Windows audio: 0x%08lx\n", hr);
        ExitProcess(1);
    }
}

WAVEFORMATEX format(int rate) {
    WAVEFORMATEX f{};
    f.wFormatTag = WAVE_FORMAT_PCM;
    f.nChannels = 1;
    f.nSamplesPerSec = rate;
    f.wBitsPerSample = 16;
    f.nBlockAlign = 2;
    f.nAvgBytesPerSec = rate * 2;
    return f;
}

std::wstring default_id(IMMDeviceEnumerator* devices, EDataFlow flow) {
    ComPtr<IMMDevice> device;
    check(devices->GetDefaultAudioEndpoint(flow, eConsole, &device));
    LPWSTR id;
    check(device->GetId(&id));
    std::wstring result(id);
    CoTaskMemFree(id);
    return result;
}

// 两路都由 WASAPI 转成相同的单声道 PCM。默认输出回环包含她自己的声音，
// 仅在本地消回声使用，和排除客户端进程树的共享内放不是同一条流。
struct Endpoint {
    std::wstring id;
    ComPtr<IAudioClient> stream;
    ComPtr<IAudioCaptureClient> capture;
    std::deque<short> samples;

    Endpoint(IMMDeviceEnumerator* devices, EDataFlow flow, int rate) : id(default_id(devices, flow)) {
        ComPtr<IMMDevice> device;
        check(devices->GetDevice(id.c_str(), &device));
        check(device->Activate(__uuidof(IAudioClient), CLSCTX_ALL, nullptr, &stream));
        WAVEFORMATEX f = format(rate);
        DWORD flags = AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
        if (flow == eRender) flags |= AUDCLNT_STREAMFLAGS_LOOPBACK;
        check(stream->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 1000000, 0, &f, nullptr));
        check(stream->GetService(IID_PPV_ARGS(&capture)));
    }

    void drain() {
        for (;;) {
            UINT32 frames;
            check(capture->GetNextPacketSize(&frames));
            if (!frames) return;
            BYTE* data;
            DWORD flags;
            check(capture->GetBuffer(&data, &frames, &flags, nullptr, nullptr));
            if (flags & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) samples.clear();
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                samples.insert(samples.end(), frames, 0);
            } else {
                auto p = reinterpret_cast<const short*>(data);
                samples.insert(samples.end(), p, p + frames);
            }
            check(capture->ReleaseBuffer(frames));
        }
    }
};

void microphone(int rate) {
    ComPtr<IMMDeviceEnumerator> devices;
    check(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&devices)));
    const int frame = rate / 100;  // WebRTC 每次处理 10 毫秒
    std::vector<short> pair(2 * frame);
    for (;;) {
        Endpoint ref(devices.Get(), eRender, rate), mic(devices.Get(), eCapture, rate);
        check(ref.stream->Start());
        check(mic.stream->Start());
        ULONGLONG nextCheck = GetTickCount64() + 1000;
        for (;;) {
            if (GetTickCount64() >= nextCheck) {
                if (ref.id != default_id(devices.Get(), eRender) || mic.id != default_id(devices.Get(), eCapture)) break;
                nextCheck = GetTickCount64() + 1000;
            }
            mic.drain();
            ref.drain();
            // 以麦克风时钟为准。留一帧吸收调度抖动，回环停送时就地补静音，时钟漂移不积压。
            while (ref.samples.size() > mic.samples.size() + frame) ref.samples.pop_front();
            while (mic.samples.size() >= 2 * frame) {
                for (int i = 0; i < frame; ++i) {
                    pair[i] = mic.samples.front();
                    mic.samples.pop_front();
                    pair[frame + i] = ref.samples.empty() ? 0 : ref.samples.front();
                    if (!ref.samples.empty()) ref.samples.pop_front();
                }
                if (fwrite(pair.data(), sizeof(short), pair.size(), stdout) != pair.size() || fflush(stdout)) return;
            }
            Sleep(5);
        }
    }
}

class Activated : public RuntimeClass<RuntimeClassFlags<ClassicCom>, IActivateAudioInterfaceCompletionHandler, FtmBase> {
public:
    HANDLE done = CreateEvent(nullptr, TRUE, FALSE, nullptr);
    ComPtr<IAudioClient> client;
    HRESULT result = E_PENDING;
    ~Activated() { CloseHandle(done); }
    STDMETHODIMP ActivateCompleted(IActivateAudioInterfaceAsyncOperation* op) override {
        ComPtr<IUnknown> unknown;
        HRESULT activated;
        result = op->GetActivateResult(&activated, &unknown);
        if (SUCCEEDED(result)) result = activated;
        if (SUCCEEDED(result)) result = unknown.As(&client);
        SetEvent(done);
        return S_OK;
    }
};

void loopback(DWORD pid, int rate) {
    AUDIOCLIENT_ACTIVATION_PARAMS parameters{};
    parameters.ActivationType = AUDIOCLIENT_ACTIVATION_TYPE_PROCESS_LOOPBACK;
    parameters.ProcessLoopbackParams.TargetProcessId = pid;
    parameters.ProcessLoopbackParams.ProcessLoopbackMode = PROCESS_LOOPBACK_MODE_EXCLUDE_TARGET_PROCESS_TREE;
    PROPVARIANT value{};
    value.vt = VT_BLOB;
    value.blob.cbSize = sizeof(parameters);
    value.blob.pBlobData = reinterpret_cast<BYTE*>(&parameters);
    auto callback = Make<Activated>();
    ComPtr<IActivateAudioInterfaceAsyncOperation> operation;
    check(ActivateAudioInterfaceAsync(VIRTUAL_AUDIO_DEVICE_PROCESS_LOOPBACK, __uuidof(IAudioClient),
                                     &value, callback.Get(), &operation));
    if (WaitForSingleObject(callback->done, 10000) != WAIT_OBJECT_0) ExitProcess(2);
    check(callback->result);
    auto client = callback->client;
    WAVEFORMATEX f = format(rate);
    check(client->Initialize(AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_LOOPBACK |
                            AUDCLNT_STREAMFLAGS_EVENTCALLBACK | AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM,
                            200000, 0, &f, nullptr));
    HANDLE event = CreateEvent(nullptr, FALSE, FALSE, nullptr);
    check(client->SetEventHandle(event));
    ComPtr<IAudioCaptureClient> capture;
    check(client->GetService(IID_PPV_ARGS(&capture)));
    check(client->Start());
    ULONGLONG last = GetTickCount64();
    for (;;) {
        DWORD waited = WaitForSingleObject(event, 20);
        if (waited == WAIT_FAILED) check(HRESULT_FROM_WIN32(GetLastError()));
        UINT32 available;
        check(capture->GetNextPacketSize(&available));
        ULONGLONG now = GetTickCount64();
        if (!available && now - last >= 20) {
            // 回环安静时也交时钟；Python 能切完末句，也能发现进程真的停流。
            std::vector<BYTE> silence(rate / 50 * f.nBlockAlign);
            fwrite(silence.data(), 1, silence.size(), stdout);
            fflush(stdout);
            last = now;
        }
        while (available) {
            BYTE* data;
            UINT32 frames;
            DWORD flags;
            check(capture->GetBuffer(&data, &frames, &flags, nullptr, nullptr));
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) {
                std::vector<BYTE> silence(frames * f.nBlockAlign);
                fwrite(silence.data(), 1, silence.size(), stdout);
            } else {
                fwrite(data, f.nBlockAlign, frames, stdout);
            }
            fflush(stdout);
            last = GetTickCount64();
            check(capture->ReleaseBuffer(frames));
            check(capture->GetNextPacketSize(&available));
        }
    }
}

DWORD client;
bool headphones(IMMDevice* output) {
    ComPtr<IPropertyStore> store;
    if (FAILED(output->OpenPropertyStore(STGM_READ, &store))) return false;
    PROPVARIANT value{};
    bool isolated = SUCCEEDED(store->GetValue(PKEY_AudioEndpoint_FormFactor, &value)) &&
        value.vt == VT_UI4 && (value.ulVal == Headphones || value.ulVal == Headset);
    PropVariantClear(&value);
    return isolated;
}

void status() {
    ComPtr<IMMDeviceEnumerator> devices;
    check(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_ALL, IID_PPV_ARGS(&devices)));
    for (;;) {
        ComPtr<IMMDeviceCollection> outputs;
        check(devices->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, &outputs));
        UINT outputs_count;
        check(outputs->GetCount(&outputs_count));
        printf("{\"pids\":[");
        bool first = true, heard = false, isolated = true;
        for (UINT n = 0; n < outputs_count; ++n) {
        ComPtr<IMMDevice> output;
        check(outputs->Item(n, &output));
        ComPtr<IAudioSessionManager2> manager;
        check(output->Activate(__uuidof(IAudioSessionManager2), CLSCTX_ALL, nullptr, &manager));
        ComPtr<IAudioSessionEnumerator> sessions;
        check(manager->GetSessionEnumerator(&sessions));
        int count;
        check(sessions->GetCount(&count));
        for (int i = 0; i < count; ++i) {
            ComPtr<IAudioSessionControl> session;
            check(sessions->GetSession(i, &session));
            ComPtr<IAudioMeterInformation> meter;
            check(session.As(&meter));
            float peak;
            check(meter->GetPeakValue(&peak));
            if (peak <= 0.0001f) continue;
            ComPtr<IAudioSessionControl2> details;
            check(session.As(&details));
            DWORD pid;
            check(details->GetProcessId(&pid));
            if (pid == client) {
                heard = true;
                isolated = isolated && headphones(output.Get());
            }
            printf("%s%lu", first ? "" : ",", pid);
            first = false;
        }
        }
        printf("],\"headphones\":%s}\n", heard && isolated ? "true" : "false");
        fflush(stdout);
        Sleep(100);
    }
}

HWND window;
DWORD trigger = VK_CONTROL;

BOOL CALLBACK find_window(HWND hwnd, LPARAM) {
    DWORD pid;
    GetWindowThreadProcessId(hwnd, &pid);
    // 指东西的那个框点不了，不算
    if (pid != client || !IsWindowVisible(hwnd) || GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_NOACTIVATE) return TRUE;
    window = hwnd;
    return FALSE;
}

LRESULT CALLBACK on_key(int code, WPARAM message, LPARAM data) {
    static bool held, mixed;
    static DWORD down, last;  // last：上一次单点 Ctrl 是什么时候，0 是没有
    if (code == HC_ACTION) {
        auto key = reinterpret_cast<KBDLLHOOKSTRUCT*>(data);
        bool ctrl = MapVirtualKeyW(key->scanCode, MAPVK_VSC_TO_VK) == trigger, up = key->flags & LLKHF_UP;
        if (!ctrl && !up) {  // 夹了别的键，是 Ctrl+C 这种
            mixed = true;
            last = 0;
        } else if (ctrl && !up && !held) {
            held = true;
            mixed = false;
            down = key->time;
        } else if (ctrl && up && held) {
            held = false;
            if (mixed || key->time - down > 300) {
                last = 0;
            } else if (last && key->time - last <= 400) {
                last = 0;
                PostThreadMessageW(GetCurrentThreadId(), WM_APP, 0, 0);
            } else {
                last = key->time;
            }
        }
    }
    return CallNextHookEx(nullptr, code, message, data);  // 只看不拦
}

// 连按两次 Ctrl：把客户端拉到前面，说一声。客户端关了跟着退。
void keys() {
    HANDLE alive = OpenProcess(SYNCHRONIZE, FALSE, client);
    if (!alive || !SetWindowsHookExW(WH_KEYBOARD_LL, on_key, GetModuleHandleW(nullptr), 0)) ExitProcess(1);
    while (MsgWaitForMultipleObjects(1, &alive, FALSE, INFINITE, QS_ALLINPUT) != WAIT_OBJECT_0) {
        MSG message;
        while (PeekMessageW(&message, nullptr, 0, 0, PM_REMOVE)) {
            if (message.message != WM_APP) continue;
            window = nullptr;
            EnumWindows(find_window, 0);
            // 系统只让刚收到输入的程序抢到前面，先补一个没有意义的按键
            keybd_event(0xE8, 0, KEYEVENTF_KEYUP, 0);
            SetForegroundWindow(window);
            puts("input");
            fflush(stdout);
        }
    }
    ExitProcess(0);
}

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    check(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
    _setmode(_fileno(stdout), _O_BINARY);
    std::string mode = argv[1];
    if (mode == "status") { if (argc > 2) client = strtoul(argv[2], nullptr, 10); status(); }
    if (mode == "keys") {
        client = strtoul(argv[2], nullptr, 10);
        if (argc > 3 && std::string(argv[3]) == "Shift") trigger = VK_SHIFT;
        if (argc > 3 && std::string(argv[3]) == "Alt") trigger = VK_MENU;
        keys();
    }
    if (argc != 4) return 2;
    if (mode == "mic_ref") microphone(atoi(argv[3]));
    if (mode == "sound") loopback(strtoul(argv[2], nullptr, 10), atoi(argv[3]));
    return 2;
}
