"""离线试用这家工具。"""
from main import YouTube
from sandbox.tools.web_smoke import smoke

smoke(YouTube, "youtube")
