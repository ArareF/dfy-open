"""离线试用这家工具。"""
from main import Bili
from sandbox.tools.web_smoke import smoke

smoke(Bili, "bili")
