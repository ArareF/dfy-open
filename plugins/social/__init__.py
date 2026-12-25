"""社交收件箱。定时只收件，打开和互动由她自己选。"""

from plugins.common import ToolError

NAME = "社交收件箱"
WAIT_FILE = NAME + ".wait"
POLL_MINUTES = 15
POLL_COMMAND = "cd 工具 && PYTHONPATH=/opt/dfy:. /opt/venv/bin/python -P -m social poll"


class PartialPoll(ToolError):
    """已有部分提醒，下一页或另一个分类没收到。"""

    def __init__(self, message: str, items: list[dict]):
        super().__init__(message)
        self.items = items
