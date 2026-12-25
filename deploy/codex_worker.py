"""串行运行独立的 Codex 任务。只通过专用 Unix 套接字接收身体的请求。"""
import base64
import ctypes
import json
import os
from pathlib import Path
import re
import signal
import socketserver
import struct
import subprocess
import tempfile
import threading
from http.client import HTTPException
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

CLI = "/bin/codex"
HOST = "/bin/codex-code-mode-host"  # 内置生图经它调用，关掉它就画不出来
AUTH_FILE = Path("/auth/auth.json")
SOCKET = Path("/ipc/codex.sock")
LOCK = threading.Lock()
LIMIT = 64 << 20
DETAIL_MAX_CHARS = 280
MIN_SECRET_LEN = 8

# 脱敏兜底正则：与按原文精确替换配合使用（Bearer、JWT、sk-、常见 JSON 凭据字段）
_SECRET_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+", re.I),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"),
    re.compile(r'("(?:access_token|refresh_token|id_token|api_key|authorization)"\s*:\s*")[^"]+(")', re.I),
)
_SECRET_KEY_HINT = re.compile(r"(token|secret|key|auth|password|cookie|session)", re.I)


def extract_secrets(*blobs: bytes | None) -> tuple[str, ...]:
    """从任务前后的 auth.json 字节中提取凭据字符串原文，用于精确脱敏（长串优先）。"""
    found: set[str] = set()

    def walk(obj, sensitive: bool = False) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                is_sec = sensitive or bool(_SECRET_KEY_HINT.search(str(k)))
                walk(v, is_sec)
        elif isinstance(obj, list):
            for x in obj:
                walk(x, sensitive)
        elif isinstance(obj, str) and sensitive and len(obj) >= MIN_SECRET_LEN:
            found.add(obj)

    for raw in blobs:
        if not raw:
            continue
        try:
            walk(json.loads(raw))
        except ValueError:
            continue
    return tuple(sorted(found, key=len, reverse=True))


def scrub(text: str, limit: int = DETAIL_MAX_CHARS, *, secrets: tuple[str, ...] = ()) -> str:
    """清理换行和可能出现的凭证（先按 auth.json 原文精确替换，再用正则兜底），截短成一行摘要。"""
    cleaned = " ".join((text or "").split())
    for secret in secrets:
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub(r"\1[REDACTED]\2" if pat.groups == 2 else "[REDACTED]", cleaned)
    return cleaned if len(cleaned) <= limit else cleaned[:limit - 1] + "…"


def parse_events(out: bytes) -> list[dict]:
    """逐行解析 --json 输出；遇到非 JSON 行跳过不崩。"""
    events = []
    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            events.append(obj)
    return events


def failure_detail(returncode: int, events: list[dict], err: bytes, *, secrets: tuple[str, ...] = ()) -> str:
    """从 --json 事件和 stderr 尾部提取脱敏后的真实失败原因。"""
    reasons: list[str] = []
    for ev in events:
        kind = ev.get("type")
        if kind in ("error", "turn.failed"):
            msg = ev.get("message")
            if not msg and isinstance(ev.get("error"), dict):
                msg = ev["error"].get("message") or ev["error"].get("code")
            if isinstance(msg, str) and msg.strip():
                reasons.append(msg.strip())
    if not reasons and err:
        lines = [ln.strip() for ln in err.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if lines:
            reasons.append(" | ".join(lines[-3:]))
    parts = []
    if returncode:
        parts.append(f"rc={returncode}")
    if reasons:
        parts.append(reasons[-1])
    elif events:
        parts.append(f"last={events[-1].get('type', '?')}")
    return scrub(" ".join(parts), secrets=secrets)


def _prepare_auth(home: Path, auth_file: Path = AUTH_FILE) -> bytes | None:
    """在 LOCK 内把凭证拷进任务目录，让 Codex 刷新令牌时能本地写入，不直接暴露原文件。"""
    if not auth_file.is_file():
        return None
    before = auth_file.read_bytes()
    target = home / "auth.json"
    target.write_bytes(before)
    os.chmod(target, 0o600)
    return before


def _read_copy(home: Path) -> bytes | None:
    """安全读取任务目录里的 auth.json 副本，不向外抛 OSError。"""
    target = home / "auth.json"
    try:
        if not target.is_file() or target.is_symlink():
            return None
        return target.read_bytes()
    except OSError:
        return None


def _sync_auth(home: Path, before: bytes | None, auth_file: Path = AUTH_FILE) -> tuple[bool, bytes | None]:
    """若任务期间凭证发生变化且仍是合法 JSON，原子写回登录卷。
    返回 (是否写回成功, 任务后的副本字节)。任何磁盘/只读异常都不向外抛出，避免吞掉已完成的任务结果。"""
    after = _read_copy(home)
    if before is None or not after or after == before:
        return False, after
    try:
        parsed = json.loads(after)
        if not isinstance(parsed, dict) or not parsed:
            return False, after
    except ValueError:
        return False, after
    tmp = auth_file.parent / f".{auth_file.name}.tmp.{os.getpid()}"
    try:
        # 替换前复核原文件是否已被外部重登改写，避免旧任务把新登录盖回去
        if auth_file.is_file() and auth_file.read_bytes() != before:
            print("codex auth changed externally, skipping writeback", flush=True)
            return False, after
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(after)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, auth_file)
        print("codex auth refreshed and synced", flush=True)
        return True, after
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        print(f"codex auth writeback skipped: {type(e).__name__}", flush=True)
        return False, after


def restrict_exec():
    # x86_64 Linux Landlock。只允许启动 Codex 主程序和它的 Code Mode 宿主，内核不支持时拒绝启动服务。
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    rules = syscall(444, struct.pack("Q", 1), 8, 0)
    if rules < 0:
        raise OSError(ctypes.get_errno(), "无法限制外部程序")
    for path in (CLI, HOST):
        fd = os.open(path, os.O_PATH)
        failed = syscall(445, rules, 1, struct.pack("Qi", 1, fd), 0)
        os.close(fd)
        if failed:
            raise OSError(ctypes.get_errno(), "无法限制外部程序")
    if syscall(446, rules, 0):
        raise OSError(ctypes.get_errno(), "无法限制外部程序")
    os.close(rules)


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("音频下载意外重定向")


def sound_files(items):
    # 只从 Sound 的原始工具事件提取文件，模型回复和用户描述都不能指定下载地址。
    links = [c for i in items if i["type"] == "mcp_tool_call" and i["server"] == "codex_apps"
             and i["tool"] in ("sound.generate_audio", "sound.get_audio_result")
             for c in (i["result"] or {}).get("content", []) if c["type"] == "resource_link"]
    if not links:
        return {"error": "Sound 未交回音频，任务可能未完成，请勿自动重发"}
    opener = build_opener(ProxyHandler({"https": "http://gate:8181"}), NoRedirects())
    result = {}
    try:
        for mime, key in (("audio/wav", "data"), ("application/octet-stream", "state")):
            link, = [c for c in links if c["mimeType"] == mime]
            url = link["_meta"]["openai/downloadUrl"]
            parsed = urlsplit(url)
            size = link["size"]
            # 180 秒双声道 WAV 约 33 MiB，两份文件编码后一共须低于 64 MiB。
            limit = (36 if key == "data" else 10) << 20
            if (parsed.scheme != "https" or not re.fullmatch(r"sdmnt[a-z0-9]+[.]oaiusercontent[.]com", parsed.netloc)
                    or not link["uri"].startswith("sediment://") or not 0 < size <= limit):
                raise ValueError
            with opener.open(url, timeout=20) as response:
                data = response.read(size + 1)
                if response.status != 200 or len(data) != size:
                    raise ValueError
            if key == "data" and (data[:4] != b"RIFF" or data[8:12] != b"WAVE"):
                raise ValueError
            result[key] = base64.b64encode(data).decode()
    except (OSError, HTTPException, ValueError, KeyError, TypeError) as exc:
        return {"error": f"Sound 文件未能完整取回（{type(exc).__name__}），请勿重复生成"}
    return result


def run(job, work):
    sound = job["mode"] == "sound"
    image = job["mode"] == "image"
    home = work / "home"
    home.mkdir(mode=0o700)
    before_auth = _prepare_auth(home)
    after_auth = None
    args = [CLI, "exec", "--strict-config", "--ephemeral", "--ignore-user-config", "--ignore-rules",
            "--skip-git-repo-check", "--sandbox", "read-only", "-c", 'approval_policy="never"',
            "-c", 'web_search="disabled"', "-c", 'cli_auth_credentials_store="file"', "--json"]
    for feature in ("shell_tool", "unified_exec", "multi_agent", "view_image"):
        args.extend(["--disable", feature])
    if sound:
        args.extend(["--enable", "apps", "--enable", "plugins", "-c", "apps._default.enabled=false",
                     "-c", "apps.connector_openai_audiogen.enabled=true"])
    else:
        args.extend(["--disable", "plugins"])
    args.extend(["--enable" if image else "--disable", "image_generation"])
    for i, encoded in enumerate(job["images"]):
        ref = work / f"ref{i}.png"
        ref.write_bytes(base64.b64decode(encoded, validate=True))
        args.append(f"--image={ref}")
    env = {"HOME": str(home), "CODEX_HOME": str(home), "TMPDIR": str(work / "tmp"),
           "HTTPS_PROXY": "http://gate:8181", "HTTP_PROXY": "http://gate:8181"}
    (work / "tmp").mkdir()
    try:
        with subprocess.Popen([*args, "--", "-"], cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, start_new_session=True) as proc:
            try:
                out, err = proc.communicate(job["prompt"].encode(), timeout=job["timeout"])
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return {"error": "Codex 超时"}
    finally:
        _, after_auth = _sync_auth(home, before_auth)
    events = parse_events(out)
    if proc.returncode or not events or events[-1].get("type") != "turn.completed":
        if sound:
            return {"error": "Sound 未完成，请检查订阅和网络"}
        secrets = extract_secrets(before_auth, after_auth)
        detail = failure_detail(proc.returncode, events, err, secrets=secrets)
        print(f"codex failed ({job['mode']}): {detail or 'unknown'}", flush=True)
        return {"error": f"Codex 未完成（{detail}）" if detail else "Codex 未完成，请检查订阅登录、网络或额度"}
    items = [e["item"] for e in events if e.get("type") == "item.completed"]
    result = {"usage": events[-1]["usage"]}
    if sound:
        return sound_files(items)
    if image:
        files = list((home / "generated_images").glob("**/*.png"))
        if len(files) != 1 or files[0].is_symlink() or not files[0].resolve().is_relative_to(home):
            return {"error": "Codex 没有交回唯一的 PNG 文件"}
        result["data"] = base64.b64encode(files[0].read_bytes()).decode()
    else:
        texts = [i["text"] for i in items if i.get("type") == "agent_message"]
        if not texts or not texts[-1].strip():
            return {"error": "Codex 未交回计划"}
        result["text"] = texts[-1]
    return result


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(10)
        line = self.rfile.readline(LIMIT + 1)
        if len(line) > LIMIT or not line.endswith(b"\n"):
            return
        if not LOCK.acquire(False):
            reply = {"error": "Codex 正在处理另一件事"}
        else:
            try:
                job = json.loads(line)
                if job["mode"] not in ("image", "helper", "sound") or not 0 < job["timeout"] <= 300:
                    raise ValueError("请求参数不合法")
                with tempfile.TemporaryDirectory(dir="/jobs") as directory:
                    reply = run(job, Path(directory))
            except (KeyError, TypeError, ValueError, OSError) as e:
                reply = {"error": "Codex 调用失败：" + type(e).__name__}
            finally:
                LOCK.release()
        self.wfile.write(json.dumps(reply).encode() + b"\n")


if __name__ == "__main__":
    restrict_exec()
    SOCKET.unlink(missing_ok=True)
    with socketserver.ThreadingUnixStreamServer(str(SOCKET), Handler) as server:
        SOCKET.chmod(0o660)
        server.serve_forever()
