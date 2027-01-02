"""眼睛和耳朵：变化比较、涂黑、切段。没有语义判断。"""
import io
import math
from array import array
from collections import deque

from PIL import Image, ImageDraw


class Pictures:
    def __init__(self, config):
        self.c = config
        self.previous = b""
        self.shown = None
        self.waiting = False
        self.pending = None
        self.owed = False
        self.cells = deque(maxlen=config["cell_count"])

    def prepare(self, image, masks):
        image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        for box in masks:
            draw.rectangle(box, fill="black")
        scale = math.sqrt(math.prod(self.c["image_size"]) / (image.width * image.height))
        if scale < 1:
            image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.LANCZOS)
        return image

    def sample(self, image):
        return image.resize(tuple(self.c["compare_size"]), Image.Resampling.BOX).convert("L").tobytes()

    def main(self, image, at):
        self.previous = self.sample(image)
        self.shown = at
        self.pending = None
        self.owed = False

    def choose(self, image, at, cadence, requested=False):
        """变化和判过的图比。到点补主图用当下这张，不再为中间帧付费。"""
        waiting = self.waiting and at - self.shown < cadence["wait"]
        if self.shown is None or requested or (not waiting and at - self.shown >= cadence["min_gap" if self.owed else "max_gap"]):
            self.main(image, at)
            self.waiting = not requested
            return "main"
        if self.pending and at - self.pending[0] >= cadence["wait"]:
            self.pending = None
            self.previous = b""
        sample = self.sample(image)
        if self.previous and sum(abs(a - b) for a, b in zip(sample, self.previous)) < self.c["change_min"] * 255 * len(sample):
            return ""
        if self.owed or self.pending:
            if self.owed:
                self.previous = sample
            cell = image.copy()
            cell.thumbnail((self.c["cell_size"],) * 2)
            self.cells.append((at, cell))
            return ""
        self.pending = at, image, sample
        return "probe"

    def defer(self, at, previous):
        if self.shown is not None and abs(self.shown - at) < 1e-5:
            self.shown = previous
            self.waiting = False
            self.owed = True

    def picked(self, action, at):
        if not self.pending or abs(self.pending[0] - at) > 1e-5:
            return None
        at, image, sample = self.pending
        if action != "retry":
            self.previous = sample
        self.pending = None
        if action == "owed":
            self.owed = True
        elif action == "full":
            self.main(image, at)
            self.waiting = True
            return image
        elif action == "write":
            return image

    def part(self, image, stage):
        if stage in ("probe", "write"):
            scale = math.sqrt(self.c[stage + "_pixels"] / (image.width * image.height))
            if scale < 1:
                image = image.resize((max(1, int(image.width * scale)), max(1, int(image.height * scale))), Image.Resampling.BILINEAR)
        return self.encode(image)

    def encode(self, image):
        out = io.BytesIO()
        image.save(out, "WEBP", quality=self.c["webp_quality"])
        return out.getvalue()


class EchoCanceller:
    """本机消回声。每次一对 10 毫秒单声道帧，先送播放参照，只交回处理过的麦克风。"""

    def __init__(self, config):
        from livekit import rtc

        self.frame = rtc.AudioFrame
        self.rate = config["rate"]
        self.samples = config["block"]
        self.size = 2 * self.samples
        self.window = round(config["echo_window"] * self.rate / self.samples)
        self.max_delay = round(config["echo_max_delay"] * self.rate / self.samples)
        self.check_frames = round(config["echo_check"] * self.rate / self.samples)
        self.correlation = config["echo_correlation"]
        self.margin = round(config["echo_margin"] * self.rate / self.samples)
        self.min_peak = config["echo_min_peak"]
        self.threshold = config["volume"] * 32768
        self.reset()
        self.apm = rtc.AudioProcessingModule(echo_cancellation=True, high_pass_filter=True)

    def reset(self):
        self.delay = 0
        self.candidate = None
        self.locked = False
        self.last_echo_at = 0
        self.refs = deque(maxlen=self.max_delay + self.check_frames)
        self.cleaned = []
        self.probe = []
        self.starting = True

    def measure(self):
        # GCC-PHAT 找两路的相对延迟。只采纳明显的相关峰，留少量提前量给 WebRTC 微调。
        import numpy as np

        raw = b"".join(pair for pair, _, _ in self.probe)
        frames = np.frombuffer(raw, "<i2").reshape(-1, 2, self.samples)
        mic, ref = frames.transpose(1, 0, 2).reshape(2, -1)
        n = 1 << (2 * len(mic) - 1).bit_length()
        cross = np.fft.rfft(mic, n) * np.fft.rfft(ref, n).conj()
        corr = np.abs(np.fft.irfft(cross / np.maximum(np.abs(cross), 1e-9))[:self.max_delay * self.samples])
        peak = int(corr.argmax())
        if corr[peak] < self.min_peak:
            self.candidate = None
            return
        self.last_echo_at = self.probe[-1][1]
        delay = max(0, peak // self.samples - self.margin)
        # 已对齐后，单个窗口的假峰不能让参照突然跳回零延迟。
        if self.locked:
            if abs(delay - self.delay) <= 1:
                self.candidate = None
                return
            if self.candidate is None or abs(delay - self.candidate) > 1:
                self.candidate = delay
                return
        self.delay, self.locked, self.candidate = delay, True, None

    def feed(self, pair, at, blocked):
        ref = pair[self.size:]
        if self.probe or max(map(abs, memoryview(ref).cast("h"))) >= self.threshold:
            self.probe.append((pair, at, blocked))
            if len(self.probe) == self.window:
                self.measure()
                batch, self.probe = self.probe, []
                if self.starting:
                    # 第一窗按原时刻重新送进消回声器，保留他开麦就说的半句话。
                    self.starting = False
                    for raw, end, mute in batch:
                        yield from self.checked(raw, end, mute)
                    return
            elif self.starting:
                return
        yield from self.checked(pair, at, blocked)

    def checked(self, pair, at, blocked):
        self.cleaned.append((self.clean(pair), at, blocked))
        if len(self.cleaned) < self.check_frames:
            return
        # 不按“电脑在响”静音。只去掉消回声之后仍和本机播放波形吻合的短块。
        leak = self.matches_playback()
        if leak:
            self.last_echo_at = at
        for pcm, end, mute in self.cleaned:
            yield bytes(self.size) if leak else pcm, end, mute
        self.cleaned.clear()

    def matches_playback(self):
        import numpy as np

        mic = np.frombuffer(b"".join(p for p, _, _ in self.cleaned), "<i2").astype(float)
        if np.max(np.abs(mic)) < self.threshold:
            return False
        ref = np.frombuffer(b"".join(self.refs), "<i2").astype(float)
        if len(ref) < len(mic) or not ref.any():
            return False
        # 一阶差分削弱低频共振。滑动归一化，音量不同也能比，覆盖声卡延迟突变。
        x, y = np.diff(mic), np.diff(ref)
        energy = np.r_[0., np.cumsum(y * y)]
        norms = np.sqrt((energy[len(x):] - energy[:-len(x)]) * np.dot(x, x))
        score = np.abs(np.correlate(y, x, "valid")) / np.maximum(norms, 1)
        return score.max() >= self.correlation

    def clean(self, pair):
        self.refs.append(pair[self.size:])
        reference = self.refs[-1 - self.delay] if len(self.refs) > self.delay else bytes(self.size)
        ref = self.frame(bytearray(reference), self.rate, 1, self.samples)
        mic = self.frame(bytearray(pair[:self.size]), self.rate, 1, self.samples)
        self.apm.process_reverse_stream(ref)
        self.apm.set_stream_delay_ms(0)
        self.apm.process_stream(mic)
        return bytes(mic.data)


class SpeechDetector:
    """本机 Silero VAD。仅判断人声，不转字，不保留前一段的状态。"""

    def __init__(self, config):
        from importlib.util import find_spec
        from pathlib import Path
        import onnxruntime as ort

        folder = next(iter(find_spec("faster_whisper").submodule_search_locations))
        ort.disable_telemetry_events()
        options = ort.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.model = ort.InferenceSession(str(Path(folder) / "assets/silero_vad_v6.onnx"), options,
                                          providers=["CPUExecutionProvider"])
        self.c = config

    def accepts(self, pcm, echo):
        import numpy as np

        # Silero v6 每帧 512 个采样点，每帧前面再带上前一帧末尾的 64 点。
        frame, context = 512, 64
        samples = np.frombuffer(pcm, "<i2").astype(np.float32) / 32768
        need = math.ceil(self.c["speech_seconds"] * self.c["rate"] / frame)
        if len(samples) < need * frame:
            return False
        padded = np.pad(samples, (context, -len(samples) % frame))
        frames = np.lib.stride_tricks.sliding_window_view(padded, frame + context)[::frame]
        state = np.zeros((1, 1, 128), dtype=np.float32)
        scores = self.model.run(None, {"input": np.ascontiguousarray(frames), "h": state, "c": state})[0].ravel()
        # 模型在停顿后仍有惯性，静音不能凑足连续人声时长。
        rms = np.sqrt(np.mean(frames[:, context:] ** 2, axis=1))
        scores = scores * (rms >= self.c["volume"])
        threshold = self.c["speech_with_echo" if echo else "speech_threshold"]
        return np.convolve(scores, np.ones(need) / need, "valid").max() >= threshold


class Segmenter:
    def __init__(self, config, pause=False):
        self.c = config
        self.pause = pause
        self.pre = deque(maxlen=round(config["preroll"] * config["rate"] / config["block"]))
        self.parts = []
        self.quiet = self.voiced = self.count = 0
        self.start = 0.0
        self.end = 0.0
        self.more = False
        self.continuing = False
        self.paused = False

    def feed(self, pcm, end):
        self.end = end
        samples = array("h", pcm)
        self.level = math.sqrt(sum(v * v for v in samples) / len(samples)) / 32768
        loud = self.level >= self.c["volume"]
        duration = len(samples) / self.c["rate"]
        began = loud and not self.parts and (not self.continuing or self.paused)
        if self.paused:
            if not loud:
                self.pre.append(pcm)
                self.quiet += len(samples)
                return False, self.finish() if self.quiet >= round(self.c["quiet"] * self.c["rate"]) else ()
            self.paused = False
        if not self.parts and (loud or self.continuing):
            self.parts = list(self.pre)
            self.count = sum(len(p) for p in self.pre) // 2
            self.pre.clear()
            self.start = end - duration - sum(len(p) for p in self.parts) / (2 * self.c["rate"])
        if not self.parts and not loud and not self.continuing:
            self.pre.append(pcm)
            return False, ()
        self.parts.append(pcm)
        self.quiet = 0 if loud else self.quiet + len(samples)
        self.count += len(samples)
        if loud:
            self.voiced += len(samples)
        ended = self.quiet >= round(self.c["quiet"] * self.c["rate"])
        full = self.count >= self.c["segment"] * self.c["rate"]
        paused = (self.pause and not (ended or full)
                  and self.quiet >= round(self.c["pause"] * self.c["rate"])
                  and self.voiced >= self.c["min_voice"] * self.c["rate"])
        if not (ended or full or paused):
            return began, ()
        quiet = self.quiet
        if paused:
            self.pre.extend(self.parts[-self.pre.maxlen:])
        segment = self.finish(paused)
        self.more = self.continuing = not ended and bool(segment)
        self.paused = paused
        if paused:
            self.quiet = quiet
        return began, segment

    def finish(self, paused=False):
        raw = b"".join(self.parts)
        if paused or self.quiet >= round(self.c["quiet"] * self.c["rate"]):
            raw = raw[:2 * (self.count - self.quiet + round(self.c["preroll"] * self.c["rate"]))]
        segment = ()
        if self.continuing or self.voiced >= self.c["rate"] * self.c["min_voice"]:
            segment = (self.end, self.end, b"") if self.pause and not raw else (self.start, self.start + len(raw) / (2 * self.c["rate"]), raw)
        self.voiced = self.count = 0
        self.parts, self.quiet = [], 0
        self.more = self.continuing = False
        self.paused = False
        return segment
