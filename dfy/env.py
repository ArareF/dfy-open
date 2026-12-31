"""读 .env。"""
from pathlib import Path


def read_env():
    lines = Path(".env").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
