"""用独立测试网络验证身体通过 MCP 接入工作室，不连接正式档案。

和 scripts/smoke_studio.py 一样只对着单独起的测试工作室跑（起法见那个文件开头），身体也用同一个测试项目里的：

    docker compose -p dfy-smoke run --rm --no-deps -e DFY_STUDIO_SMOKE=1 --entrypoint python body \\
        scripts/smoke_studio_body.py

地址照正式配置（config.PLUGIN_SERVERS["studio"]），在测试项目的网络里它指的就是测试工作室。没设 DFY_STUDIO_SMOKE=1 不跑。
"""

import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from dfy import config  # noqa: E402
from dfy.plugins import McpPlugins  # noqa: E402
from dfy.tools import Result  # noqa: E402
from dfy.tools.external import Outside, tools_from  # noqa: E402


def main() -> None:
    plugins = McpPlugins({"studio": config.PLUGIN_SERVERS["studio"]})
    listing = plugins.list_tools()
    assert listing["studio"]["ok"], listing
    declared, skipped = tools_from(listing)
    names = {item.tool.name for item in declared}
    assert {"studio_write", "studio_run", "studio_preview", "studio_view", "studio_job_start",
            "studio_jobs", "studio_my_smoke"} <= names, (names, skipped)  # my_smoke 是 smoke_studio.py 写的
    assert "studio_messages" not in names  # 留言给身体取，不是它的工具
    with TemporaryDirectory() as directory:
        senses = SimpleNamespace(screen=lambda _source, _title, text: text, hidden=lambda *_: (False, True))
        outside = Outside(lambda *_: None, plugins, senses, Path(directory), declared)
        result = outside.call("studio", "view", {"path": ".studio-preview.png"})
        assert isinstance(result, Result) and result.images, result
        assert (Path(directory) / config.SEEN_IMAGES / result.images[0]["file"]).is_file()
        assert "通了" in outside.call("studio", "my_smoke", {"word": "通了"})
        got, why = outside.io("studio", config.STUDIO_MESSAGES, {})
        assert why is None and isinstance(got["structured"]["messages"], list), (got, why)
    print("身体读取工具清单、开放执行、自制工具、取留言、接收并保存工作室图片：通过")


if __name__ == "__main__":
    if os.environ.get("DFY_STUDIO_SMOKE") != "1":
        sys.exit("只对着单独起的测试工作室跑，确认了就设 DFY_STUDIO_SMOKE=1（见文件开头）")
    main()
