"""桌宠通道的同步 WebSocket 文本帧解析和限时发送。"""

import json
import threading

from websockets.sync.server import ServerConnection


def send(conn: ServerConnection, text: str, timeout: float) -> None:
    # 对端半开时发送会堵住，心跳也排在它后面。
    failed: list[BaseException] = []

    def write() -> None:
        try:
            conn.send(text)
        except BaseException as e:
            failed.append(e)

    writer = threading.Thread(target=write, name="ws-send", daemon=True)
    writer.start()
    writer.join(timeout)
    if writer.is_alive():
        conn.close_socket()
        raise TimeoutError("推给客户端超时，掐断了这个连接")
    if failed:
        raise failed[0]


def parse_frame(raw: str | bytes) -> dict | None:
    if not isinstance(raw, str):
        return None
    try:
        msg = json.loads(raw)
    except ValueError:
        return None
    return msg if isinstance(msg, dict) else None
