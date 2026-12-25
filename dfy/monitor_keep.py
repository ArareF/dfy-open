"""监视器手里那份折好的结果：存着，重启接上，只补读新的。打开页面从不等着读档案。

- 后台一直跟着档案往下读，每折 CHECKPOINT_EVENTS 条存一次（监视器自己的卷，不进数据目录）。
- 代码和存的时候一样，接上就能用。
- 代码变过，旧规则折的数可能不对：接得上就先用着，后台按现在的规则从头折一份，折完换上。
  变没变是比源码比出来的，不用谁记着改版本号。接不上（字段对不上了）就写"正在翻档案"，折完才有。

存的东西随时可以删，删了就从头折一遍。它只由监视器自己写、自己读，所以直接用 pickle。
"""

import hashlib
import logging
import os
import pickle
import sys
import threading
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path

from . import config
from .clock import Clock
from .vitals import Vitals

log = logging.getLogger(__name__)


def code() -> str:
    """监视器这个进程用到的 dfy 源码合起来的指纹。"""
    files = sorted({m.__file__ for name, m in list(sys.modules.items())
                    if name.split(".")[0] == __package__ and getattr(m, "__file__", None)})
    h = hashlib.sha256(sys.version.encode())
    for f in files:
        h.update(Path(f).read_bytes())
    return h.hexdigest()


class Keep:
    """给页面用的和 Vitals 一样：report、history。make 造一个还没读过档案的 Vitals。"""

    def __init__(self, make: Callable[[], Vitals], clock: Clock, path: Path | None = None):
        self._make = make
        self._clock = clock
        self._path = path  # None：不存（本机预览），每次启动从头折
        self._code = code()
        self._current: Vitals | None = None  # 页面看的这一份
        self._fresh = False  # 它是不是全按现在的代码折的
        self._building: Vitals | None = None  # 正在后台从头折的
        self._saved = 0  # 存到第几条

    # ---- 后台 ----

    def run(self, stop: threading.Event) -> None:
        self._load()
        while True:
            try:
                self.step()
            except Exception:  # 身体正在重启、档案一时打不开：过一会儿再来
                log.exception("跟读档案时出错")
            if stop.wait(config.MONITOR_FOLLOW_SECONDS):
                return

    def step(self) -> None:
        """跟到最新；手上这份不是现在的代码折的，就从头折一份换上。"""
        if self._fresh:
            self._current.follow()
        else:
            began = self._clock.now()
            self._building = self._make()
            try:
                self._building.follow()
                old, self._current = self._current, self._building
            finally:
                self._building = None
            self._fresh, self._saved = True, 0
            if old is not None:
                old.close()
            log.info("档案从头折完，到第 %d 条，用了 %.0f 秒", self._current.seq, (self._clock.now() - began).total_seconds())
        if self._path is not None and self._current.seq - self._saved >= (config.CHECKPOINT_EVENTS if self._saved else 1):
            self._save()

    def _load(self) -> None:
        """接上存着的那份。接不上不要紧，step 会从头折。"""
        if self._path is None or not self._path.exists():
            return
        vitals = self._make()
        try:
            box = pickle.loads(self._path.read_bytes())
            vitals.resume(box["fold"], box["last"])
            vitals.report(self._clock.now())  # 代码变过的话，这里能看出旧的那份还用不用得了
        except Exception as e:
            log.warning("存着的结果接不上（%s: %s），从头折", type(e).__name__, e)
            vitals.close()
            return
        self._current, self._fresh = vitals, box["code"] == self._code
        self._saved = box["last"][0]
        log.info("接上了存着的结果，从第 %d 条往下读%s", self._saved, "" if self._fresh else "；代码变过，后台另折一份")

    def _save(self) -> None:
        try:
            fold, last = self._current.kept()
            box = pickle.dumps({"code": self._code, "last": last, "fold": fold})
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._path.with_suffix(".tmp")
            tmp.write_bytes(box)
            os.replace(tmp, self._path)
        except (OSError, pickle.PicklingError, TypeError, AttributeError):
            log.exception("折好的结果没存下")
        self._saved = self._current.seq  # 没存成也等下一批再试，别每次都来

    # ---- 页面 ----

    def report(self, now: datetime) -> dict:
        if self._current is not None:
            return self._current.report(now)
        building = self._building
        return self._make().unread(now) | {"reading": building.progress() if building else 0,
                                           "refresh": config.MONITOR_READING_SECONDS}

    def history(self, to: date, n: int, now: datetime) -> dict:
        if self._current is None:
            raise FileNotFoundError("正在翻档案，过一会儿再看")
        return self._current.history(to, n, now)
