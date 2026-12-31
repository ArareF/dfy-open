"""她的声音：身体自己的念的服务，跑在 voice 容器里，
只有身体连得到（voice_inner），不出网；她改不到这里，工作室里她自己那份照旧是她的。

念日语用 voice/chibi，念中文用 voice/mandarin，都是 CPU 上的小模型，出 48 kHz（中文念完借 chibi 补高音的那段）。模型文件不在镜像里，从 VOICE_MODEL_DIR 指的目录读，
要哪几个见两边的 FILES；只载入一次。

POST /say  {"text": "...", "language": "日语", "tone": "吐槽"} → 200 audio/wav；字不对 400；还没载入完 503；没念成 500（原因在正文里）。
           language 是「日语」或「中文」，不给就是日语。tone 是语气名，只有日语用；没给的、没教过的按「平常」念。别的字段不看。
GET /health → 200 {"ready": true/false}
一次只念一句，后来的排队等。

跑：python -m voice.server（容器里由 deploy/voice.Dockerfile 起）。
"""

from __future__ import annotations

import io
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from voice import chibi, mandarin

MODEL_DIR = Path(os.environ.get("VOICE_MODEL_DIR", "/model"))
THREADS = int(os.environ.get("VOICE_THREADS", "6"))
HOST = os.environ.get("VOICE_HOST", "0.0.0.0")
PORT = int(os.environ.get("VOICE_PORT", "8090"))
MAX_CHARS = 150  # 一段最多念多少字：模型一口气最多念 32 秒，再长的一句它念不了（超了回 400，身体照文字出）
STALE_SECONDS = 55  # 排队等到这么久还没轮到的不念了：身体那边等 60 秒就走了（config.VOICE_DEADLINE_SECONDS）
MAX_BODY = 16 * 1024
LANGUAGES = ("日语", "中文")
SOCKET_TIMEOUT_SECONDS = 10  # 请求体迟迟没送完、客户端不读响应时结束连接


def log(*parts) -> None:
    print(time.strftime("%H:%M:%S"), *parts, flush=True)


class Voice:
    """念日语和中文的模型。load() 载入（这里在后台线程里），都载完才 ready。"""

    def __init__(self, model: Path = MODEL_DIR):
        self.model = model
        self.ready = False
        self._chibi = self._mandarin = None
        self._lock = threading.Lock()

    def load(self) -> None:
        """载入模型；缺文件、载不了就抛。"""
        if missing := chibi.missing(self.model) + [name for name in mandarin.FILES if not (self.model / name).is_file()]:
            raise FileNotFoundError(f"{self.model} 里缺模型文件：{'、'.join(missing)}")
        from voice.chibi.speak import Chibi  # 到这里才要 torch 那一套，测试里没有

        t0 = time.time()
        self._chibi = Chibi(self.model, THREADS)
        self._chibi.render("おはよう。")  # 第一句要多花一秒左右，载入时先念掉
        self._mandarin = mandarin.Mandarin(self.model / mandarin.FILES[0])
        self.ready = True
        log(f"载入完了（{time.time() - t0:.1f} 秒）：{self.model}，{THREADS} 个线程")

    def say(self, text: str, asked: float | None = None, *, language: str = "日语", tone: str | None = None) -> bytes | None:
        """念一段，交回 WAV；排队等到 STALE_SECONDS 还没轮到的不念了（身体已经照文字出了），交回 None。"""
        with self._lock:
            if asked is not None and time.monotonic() - asked > STALE_SECONDS:
                return None
            t0 = time.time()
            wave = self._chibi.brighten(_wave(self._mandarin.render(text))) if language == "中文" else self._chibi.render(text, tone)
            log(f"念了 {len(text)} 字{language}，{time.time() - t0:.2f} 秒")
        return _wav(wave)


def check_text(text) -> str | None:
    """念得了吗：不对就交回为什么。"""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_CHARS:
        return f"text 要是 1 到 {MAX_CHARS} 字"
    return None


def _wave(wav: bytes):
    """WAV 读成波形。"""
    import soundfile

    return soundfile.read(io.BytesIO(wav), dtype="float32")[0]


def _wav(wave) -> bytes:
    """念好的波形写成 16 位的 WAV。"""
    import soundfile

    buf = io.BytesIO()
    soundfile.write(buf, wave, chibi.RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


VOICE = Voice()


class Handler(BaseHTTPRequestHandler):
    timeout = SOCKET_TIMEOUT_SECONDS

    def do_GET(self):
        if self.path != "/health":
            return self._reply(404, {"error": "没有这个地方"})
        self._reply(200, {"ready": VOICE.ready})

    def do_POST(self):
        if self.path != "/say":
            return self._reply(404, {"error": "没有这个地方"})
        asked = time.monotonic()
        if not VOICE.ready:
            return self._reply(503, {"error": "还没载入完"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self._reply(400, {"error": "Content-Length 要是正整数"})
        if not 0 < size <= MAX_BODY:
            return self._reply(400, {"error": "请求太大或是空的"})
        try:
            body = json.loads(self.rfile.read(size))
            text = body.get("text")
        except (ValueError, AttributeError):
            return self._reply(400, {"error": "要 JSON：{\"text\": \"...\"}"})
        why = check_text(text)
        if why is not None:
            return self._reply(400, {"error": why})
        language = body.get("language", "日语")
        if language not in LANGUAGES:
            return self._reply(400, {"error": f"language 要是{'、'.join(LANGUAGES)}里的一个"})
        try:
            wav = VOICE.say(text.strip(), asked, language=language, tone=body.get("tone"))
        except Exception as e:
            log("没念成：", repr(e))
            return self._reply(500, {"error": f"{type(e).__name__}: {e}"[:300]})
        if wav is None:
            return self._reply(503, {"error": "排队太久，不念了"})
        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(wav)))
        self.end_headers()
        self.wfile.write(wav)

    def _reply(self, status: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):  # 不把每个请求打进日志（念的字在 /say 那里只记字数）
        pass


def _load() -> None:
    try:
        VOICE.load()
    except Exception as e:  # 起不来就退出，交给 compose 的重启策略再试（第一次部署常见：模型文件还没拷进来）
        log("载入失败：", f"{type(e).__name__}: {e}")
        os._exit(1)


class VoiceServer(ThreadingHTTPServer):
    daemon_threads = True


def main() -> None:
    threading.Thread(target=_load, name="voice-load", daemon=True).start()
    with VoiceServer((HOST, PORT), Handler) as server:
        log(f"在听 {HOST}:{PORT}")
        server.serve_forever()


if __name__ == "__main__":
    main()
