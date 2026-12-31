"""python -m dfy.monitor：单独一个进程。
python -m dfy.monitor 发布 desktop 2026.12.28 安装包：放上一个新版客户端。"""
import sys
from pathlib import Path

from .. import config
from ..clock import Clock
from ..env import read_env
from .server import Server, publish

env = read_env()
data = Path(env.get("DATA", "data"))
if len(sys.argv) > 1:
    publish(data / "client", sys.argv[2], sys.argv[3], Path(sys.argv[4]))
else:
    Server((env.get("HOST", "127.0.0.1"), config.MONITOR_PORT), data, env["MONITOR_TOKEN"], Clock()).serve_forever()
