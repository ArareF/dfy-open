"""healthcheck 用（compose.yaml）：工作室服务还应答就退出 0。

只看服务回不回话：不带令牌，回 401 也算活着（端口通了、事件循环还在转）。
"""

import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    port = int(os.environ.get("STUDIO_PORT", "8768"))
    host = os.environ.get("STUDIO_ALLOWED_HOST", f"studio:{port}")
    request = urllib.request.Request(f"http://127.0.0.1:{port}/mcp", headers={"Host": host})
    try:
        urllib.request.urlopen(request, timeout=10).close()
    except urllib.error.HTTPError:
        return 0  # 回了话，只是不合它的意
    except OSError as e:
        print(f"工作室没应答：{e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
