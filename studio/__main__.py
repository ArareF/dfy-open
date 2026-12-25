"""启动独立工作室服务：收拾好作品目录，恢复定时排期并记录任务中断，再接受工具调用。

监听 studio_inner 网络上的 STUDIO_PORT（默认 8768），只接受 Host 头是 STUDIO_ALLOWED_HOST（默认 studio:8768）的请求；
设了 STUDIO_TOKEN 的，还要带着这个令牌（身体那边是 DFY_STUDIO_TOKEN，compose.yaml 两边同一个值）。
作品进程连不了这个端口（deploy/entrypoint.sh 的防火墙），令牌是第二道。

环境变量（compose.yaml 给）：STUDIO_QUOTA_GB 作品目录上限（默认 40），DFY_STUDIO_PROXY 作品进程走的代理（不设就直连）。
凭证目录 /secrets 是宿主机只读挂进来的（DFY_STUDIO_SECRETS），作品进程能读，身体没挂。
她的账号在 /accounts（单独一块盘，归作品用户）：浏览器的用户目录、B 站和油管的凭证。挂了它就开那个一直开着的浏览器
（studio/browser.py），逛、新闻的代码第一次启动时放进作品目录（studio/starter.py）。BILI_HOME、YOUTUBE_HOME、
BROWSER_CDP 这几个环境变量原样交给作品进程（工具/plugins 里的代码按它们找账号和浏览器）。
"""

import logging
import os
from pathlib import Path

from plugins.common import serve

from . import starter
from .browser import Browser
from .jobs import Jobs
from .server import build_server
from .workspace import GB, MAX_REQUEST_BYTES, QUOTA_GB, Workspace

ROOT = Path("/workspace")
SNAPSHOTS = Path("/snapshots")  # 旧版的快照卷：只为第一次启动时把作品搬进作品目录
SECRETS = Path("/secrets")
ACCOUNTS = Path("/accounts")
STARTER = Path("/opt/dfy/studio")
TOOLS = Path("/opt/dfy/plugins")  # 逛、新闻的代码（新手装备），第一次启动时放进作品目录
# 原样交给作品进程的环境变量：账号在哪、浏览器的调试端口、虚拟屏幕；deno（油管的 JavaScript）往 stderr 写任何东西
# yt-dlp 都当失败，关掉它的更新检查
WORKER_ENV = ("BILI_HOME", "YOUTUBE_HOME", "BROWSER_CDP", "DISPLAY", "DENO_NO_UPDATE_CHECK")
log = logging.getLogger(__name__)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    try:
        quota = float(os.environ.get("STUDIO_QUOTA_GB") or QUOTA_GB)
    except ValueError:
        log.warning("STUDIO_QUOTA_GB 看不懂，按默认的 %s GB", QUOTA_GB)
        quota = QUOTA_GB
    accounts = ACCOUNTS if ACCOUNTS.is_dir() else None
    workspace = Workspace(ROOT, quota_bytes=int(quota * GB), secrets_dir=SECRETS if SECRETS.is_dir() else None,
                          proxy=os.environ.get("DFY_STUDIO_PROXY", ""), accounts_dir=accounts,
                          worker_env={k: os.environ[k] for k in WORKER_ENV if os.environ.get(k)})
    workspace.prepare(SNAPSHOTS, STARTER)
    installed = starter.install(workspace, TOOLS)
    if accounts is not None:
        workspace.own(accounts)
        Browser(workspace, accounts / "profile").start()
    jobs = Jobs(workspace)
    starter.start_schedules(jobs, installed)
    jobs.resume()
    jobs.start()
    if not os.environ.get("STUDIO_TOKEN"):
        log.warning("没设 STUDIO_TOKEN：只靠防火墙挡住作品进程连回这个服务")
    serve(build_server(workspace, jobs), "studio", 8768, "studio", max_request_body=MAX_REQUEST_BYTES)


if __name__ == "__main__":
    main()
