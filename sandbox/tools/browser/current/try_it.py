"""离线试用这家工具。"""
from main import Browser
from sandbox.tools.web_smoke import smoke

smoke(Browser, "browser")
