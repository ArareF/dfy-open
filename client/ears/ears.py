"""耳朵（11-07 起；第 2 步第 4 块改；11-28 换录法；12-11 麦克风也从这里录）：桌面上录他这边的声音，交给桌宠客户端。
由客户端起成子进程，命令行第一个参数是客户端的进程号。

本机不听写：这里只录、降成 16000 单声道，一小块一小块（BLOCK_SECONDS）交回去；客户端按音量切段，
切好的经身体写成字（交接文档 ask 的 write_sound）。录两路，各开各关：
- 电脑里放出来的（computer）：系统放出来的全部声音，排除客户端和它起的程序（loopback.py）。她的声音是客户端放的，
  录不进来，她说话时也不用停听。这是各程序调音量之前的声音，不跟着系统音量变。这一小块全是 0 就只报多长（quiet），
  客户端才数得出"静了多久算说完"。
- 麦克风（mic）：系统默认的录音设备，先消掉回声再交。音箱外放时电脑的声音（连她的声音）会漏进麦克风，
  拿默认输出设备的回环（调过音量、她的声音也在里面，正是漏进去的那份）当参照，用 WebRTC 的回声消除
  （livekit 的 AudioProcessingModule）减掉。12-11 拿他的 USB 麦克风加音箱外放试过：只有视频声时压下去 19 dB、
  全落在客户端那条线下面，他说话几乎不受影响（build/aec-neural/，不进仓库）。延迟它自己估，提示给 0 到 400 毫秒
  结果一样；消回声的只建一个、一直用，开关麦克风不重建（重建要再收敛几秒）。戴耳机时回环里有声音、麦克风里没有，照样过一遍。
  麦克风只在开着时才打开设备。
名单里的程序在出声的那段由客户端丢（它知道哪段在切）。音频只在内存里，不存。

stdin / stdout 各一行一个 JSON：
  收 {"cmd": "listen", "mic": true / false, "computer": true / false} / {"cmd": "quit"}；stdin 关了也退出。
  回 {"ready": true}（都开好了）、{"pcm": "<base64，16 位单声道小端>"}（电脑里放出来的一小块，有声音的）、
  {"quiet": n}（电脑那边 n 个采样的静）、{"mic": "<base64>"}（麦克风消过回声的一小块）、{"error": "..."}。
"""

import base64
import json
import sys
import threading
import time

import numpy as np

SR = 16000  # 客户端 Protocol.SOUND_RATE
BLOCK_SECONDS = 0.1  # 一小块多长（客户端 UiStyle.MIC_BLOCK_SECONDS）
BLOCK = int(SR * BLOCK_SECONDS)
FRAME = SR // 100  # 消回声一次吃 10 毫秒
READ_FRAMES = 1024
KEEP_SECONDS = 1.0  # 攒着没交的最多留多久（设备的钟和这边的钟走得不一样快，多出来的丢早的）
RESUME_GAP_SECONDS = 1.0  # 系统休眠或线程久未调度，直接从当前时刻继续交块
HEAR_RATE, HEAR_CHANNELS = 48000, 2  # 向系统要的格式（11-28 试验用的就是这个）


_OUT = threading.Lock()  # 交小块的线程、录音出错的线程都会写，一行一行别交错


def say(msg: dict) -> None:
    with _OUT:
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def to_mono_16k(raw: bytes, channels: int, rate: int) -> np.ndarray:
    """16 位交错 PCM（channels 声道、rate 采样率）降成 SR 的单声道 float32（-1～1）。按比例线性插值。"""
    pcm = np.frombuffer(raw, np.int16)
    frames = len(pcm) // channels
    if frames == 0:
        return np.zeros(0, np.float32)
    mono = pcm[: frames * channels].reshape(frames, channels).mean(axis=1).astype(np.float32) / 32768
    n = int(frames * SR / rate)
    if n == 0:
        return np.zeros(0, np.float32)
    return np.interp(np.linspace(0, frames - 1, n), np.arange(frames), mono).astype(np.float32)


def encode(samples: np.ndarray) -> str:
    """float32（-1～1）编成 16 位单声道小端的 base64。"""
    pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")
    return base64.b64encode(pcm.tobytes()).decode("ascii")


def padded(x: np.ndarray) -> np.ndarray:
    """凑成一小块：不够的后面补静。"""
    block = np.zeros(BLOCK, np.float32)
    block[: min(BLOCK, len(x))] = x[:BLOCK]
    return block


def line_for(heard: np.ndarray) -> dict:
    """电脑里放出来的一小块交回去的那一行：不够 BLOCK 的后面补静，全是 0 就是 quiet。"""
    if not np.any(heard):
        return {"quiet": BLOCK}
    return {"pcm": encode(padded(heard))}


class Canceller:
    """回声消除：mic 里减掉 ref 漏进去的那份。两样等长、都是 FRAME 的整数倍。"""

    def __init__(self):
        from livekit import rtc

        self._rtc = rtc
        self._apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)

    def _frame(self, x: np.ndarray):
        pcm = (np.clip(x, -1.0, 1.0) * 32767).astype("<i2").tobytes()
        return self._rtc.AudioFrame(bytearray(pcm), SR, 1, FRAME)

    def process(self, mic: np.ndarray, ref: np.ndarray) -> np.ndarray:
        out = np.empty(len(mic), np.float32)
        for i in range(0, len(mic) - FRAME + 1, FRAME):
            self._apm.process_reverse_stream(self._frame(ref[i:i + FRAME]))
            self._apm.set_stream_delay_ms(0)  # 它自己估；给多少结果都一样，但开着消回声就得给
            near = self._frame(mic[i:i + FRAME])
            self._apm.process_stream(near)
            out[i:i + FRAME] = np.frombuffer(bytes(near.data), "<i2").astype(np.float32) / 32768
        return out


class Ears:
    def __init__(self, canceller=None):
        self.lock = threading.Lock()
        self.canceller = canceller
        self.heard = np.zeros(0, np.float32)  # 电脑里放出来的（排除了客户端），攒着还没交的
        self.ref = np.zeros(0, np.float32)  # 默认输出设备的回环（消回声的参照），攒着还没用的
        self.mic = np.zeros(0, np.float32)  # 麦克风，攒着还没交的
        self.computer = False
        self.mic_on = False
        self._mic_gen = 0  # 第几次开麦克风：关了的那次的线程读完这一下就收

    def hear(self, raw: bytes) -> None:
        """排除客户端以后的那份（loopback.py 在它的线程里交来）。"""
        piece = to_mono_16k(raw, HEAR_CHANNELS, HEAR_RATE)
        with self.lock:
            if self.computer:
                self.heard = np.concatenate([self.heard, piece])[-int(SR * KEEP_SECONDS):]

    def _read(self, p, dev: dict, keep, alive=lambda: True) -> None:
        """一个设备一直读，读到的降成 SR 单声道交给 keep（在锁里调）。alive 为假就收。"""
        import pyaudiowpatch as pyaudio

        rate, channels = int(dev["defaultSampleRate"]), dev["maxInputChannels"]
        try:
            stream = p.open(format=pyaudio.paInt16, channels=channels, rate=rate, input=True,
                            input_device_index=dev["index"], frames_per_buffer=READ_FRAMES)
        except OSError as e:
            say({"error": f"开不了 {dev['name']}：{e}"})
            return
        try:
            while alive():
                try:
                    raw = stream.read(READ_FRAMES, exception_on_overflow=False)
                except OSError as e:
                    say({"error": f"读不了 {dev['name']}：{e}"})
                    return
                piece = to_mono_16k(raw, channels, rate)
                with self.lock:
                    keep(piece)
        finally:
            stream.close()

    def capture(self, p, dev: dict) -> None:
        """默认输出设备的回环（消回声的参照）：没声音时 WASAPI 不给数据，读就停在这儿，那段按静算。"""
        def keep(piece):
            if self.mic_on:
                self.ref = np.concatenate([self.ref, piece])[-int(SR * KEEP_SECONDS):]
        self._read(p, dev, keep)

    def record(self, p, dev: dict, gen: int) -> None:
        """麦克风：开着的这一次（gen）一直读，关了就收。"""
        def keep(piece):
            if self.mic_on and gen == self._mic_gen:
                self.mic = np.concatenate([self.mic, piece])[-int(SR * KEEP_SECONDS):]
        self._read(p, dev, keep, alive=lambda: self.mic_on and gen == self._mic_gen)

    def tick(self) -> None:
        """每 BLOCK_SECONDS 交一回。唤醒后从当前时刻继续。"""
        due = time.monotonic()
        while True:
            now = time.monotonic()
            if now - due > RESUME_GAP_SECONDS:
                due = now
            due += BLOCK_SECONDS
            time.sleep(max(0.0, due - now))
            if self.computer:
                say(self.take_block())
            for block in self.take_mic():
                say({"mic": encode(block)})

    def take_block(self) -> dict:
        """电脑里放出来的取一小块，取过的去掉。"""
        with self.lock:
            heard, self.heard = self.heard[:BLOCK], self.heard[BLOCK:]
        return line_for(heard)

    def take_mic(self) -> list[np.ndarray]:
        """麦克风攒够的每一小块，配上同样长的参照（回环没给数据的按静补上），消过回声交出去。"""
        pairs = []
        with self.lock:
            while self.mic_on and len(self.mic) >= BLOCK:
                pairs.append((self.mic[:BLOCK], padded(self.ref)))
                self.mic, self.ref = self.mic[BLOCK:], self.ref[BLOCK:]
        if self.canceller is None:
            return [m for m, _ in pairs]
        return [self.canceller.process(m, r) for m, r in pairs]

    def set_listening(self, mic: bool, computer: bool) -> bool:
        """两路各开各关；交回麦克风是不是刚打开（要起读它的线程）。"""
        with self.lock:
            if computer != self.computer:
                self.computer = computer
                self.heard = np.zeros(0, np.float32)
            opened = mic and not self.mic_on
            if mic != self.mic_on:
                self.mic_on = mic
                self._mic_gen += 1
                self.mic = np.zeros(0, np.float32)
                self.ref = np.zeros(0, np.float32)
            return opened


def default_mic(p) -> dict | None:
    """系统默认的录音设备在 WASAPI 那一套里的那一项（名字在别的接口里会被截短，按开头对）。"""
    apis = {i: p.get_host_api_info_by_index(i)["name"] for i in range(p.get_host_api_count())}
    try:
        name = p.get_default_input_device_info()["name"]
    except OSError:
        return None
    for i in range(p.get_device_count()):
        d = p.get_device_info_by_index(i)
        if (d["maxInputChannels"] > 0 and not d.get("isLoopbackDevice") and "WASAPI" in apis[d["hostApi"]]
                and d["name"].startswith(name[:20])):
            return d
    return None


def main() -> None:
    # 被桌宠拉起时标准输入输出默认是系统编码（日文系统是 CP932），固定用 UTF-8
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        ears = Ears(Canceller())
        from loopback import ProcessLoopback
        import pyaudiowpatch as pyaudio

        client = int(sys.argv[1])
        heard = ProcessLoopback(client, ears.hear, lambda why: say({"error": f"录不了电脑里的声音：{why}"}),
                                rate=HEAR_RATE, channels=HEAR_CHANNELS)
        heard.start()
        p = pyaudio.PyAudio()
        speakers = p.get_default_wasapi_loopback()
    except Exception as e:  # 装得不对、系统太旧、没给进程号：照实说，客户端就听不了
        say({"error": f"开不了录音：{e}"})
        return
    threading.Thread(target=ears.capture, args=(p, speakers), daemon=True).start()
    say({"ready": True})

    threading.Thread(target=ears.tick, daemon=True).start()
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(msg, dict):
            continue
        if msg.get("cmd") == "listen":
            if ears.set_listening(bool(msg.get("mic")), bool(msg.get("computer"))):
                dev = default_mic(p)
                if dev is None:
                    say({"error": "找不到默认的录音设备"})
                else:
                    threading.Thread(target=ears.record, args=(p, dev, ears._mic_gen), daemon=True).start()
        elif msg.get("cmd") == "quit":
            break
    heard.stop()


if __name__ == "__main__":
    main()
