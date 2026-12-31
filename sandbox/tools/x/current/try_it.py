"""离线试用这家工具。"""
from main import Twitter
from sandbox.tools.web_smoke import smoke

smoke(Twitter, "x")
