"""帮手的真机试跑：用真 key 调一次看图和子代理（带搜索），花几美分。
手脚是假的（一个内存里的 write），不碰它的工作室，也不写事件表。在服务器上：

    docker compose run --rm --no-deps body python scripts/smoke_helper.py [claude|deepseek]
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dfy import config  # noqa: E402
from dfy.clock import RealClock  # noqa: E402
from dfy.helper import Helper  # noqa: E402
from dfy.llm import Claude, OpenAICompat  # noqa: E402
from dfy.web import Web  # noqa: E402

# 16x16 的纯红 PNG
RED = "iVBORw0KGgoAAAANSUhEUgAAABAAAAAQCAIAAACQkWg2AAAAGElEQVR4nGP4z8BAEiJN9aiGUQ0MQ0kDAJD5/wGaM2eTAAAAAElFTkSuQmCC"
TASK = "搜一下 Python 最新的稳定版本号，把版本号写进 version.txt，然后写报告。"


class Files:
    names = ("studio",)

    def __init__(self):
        self.files: dict[str, str] = {}

    def list_tools(self):
        return {"studio": {"ok": True, "tools": [{
            "name": "write", "description": "写一个文字文件", "meta": {"dfy": {"level": "read"}},
            "input_schema": {"type": "object", "properties": {"path": {"type": "string"}, "text": {"type": "string"}},
                             "required": ["path", "text"]}}]}}

    def call(self, plugin, tool, args):
        self.files[args["path"]] = args["text"]
        return {"is_error": False, "structured": None, "text": f"写好了 {args['path']}"}


def main() -> None:
    which = sys.argv[1] if len(sys.argv) > 1 else "claude"
    clock = RealClock()
    files = Files()
    if which == "claude":
        key = os.environ[config.ANTHROPIC_KEY_ENV]
        calls = []
        claude = Claude(key, calls.append)
        said = claude.describe("look", config.LOOK_CLAUDE_MODEL, "你是测试。", [
            {"type": "text", "text": "这张图是什么颜色？一句话。"},
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{RED}"}}],
            effort=config.LOOK_CLAUDE_EFFORT, max_tokens=1000)
        print("看图：", said, "| 花费", round(calls[-1]["cost"], 5), calls[-1].get("served_model"))
        brain = lambda hook: Claude(key, hook)  # noqa: E731
    else:
        key = os.environ[config.ASSIST_PROVIDERS[which]["key_env"]]
        brain = lambda hook: OpenAICompat(which, key, clock, hook)  # noqa: E731
    web = Web(os.environ["DEEPSEEK_API_KEY"])
    h = Helper(brain, files, clock, web, spawn=lambda f: f())
    h.start(1, TASK, 0.5)
    total = 0.0
    for p in h.take(clock.now()):
        if p["op"] == "step":
            total += p["cost"]
            print(f"第 {p['n']} 轮：{p.get('stop')} 工具 {[c['name'] for c in p.get('calls', ())]} "
                  f"入 {p.get('input_tokens')} 缓存 {p.get('cache_hit_tokens')} 出 {p.get('output_tokens')} "
                  f"搜 {p.get('searches')} 花 {p['cost']:.4f} {p.get('error', '')}")
        else:
            print("结果：", "成" if p["ok"] else "没成", "\n报告：", p["report"])
    print("总花费", round(total, 4), "文件", files.files)


if __name__ == "__main__":
    main()
