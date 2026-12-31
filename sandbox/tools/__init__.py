"""随项目带来的第一版工具。沙盒每次启动时放进去；她改过的归她，不碰。"""
from pathlib import Path
import shutil


def install(root):
    for source in Path(__file__).parent.glob("*/current"):
        target = Path(root) / "tools" / source.parent.name / "current"
        if not target.with_name("previous").exists():  # 她换过版的才有 previous
            shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__"))
