"""镜像按锁文件装依赖（审查 B9）：deploy/requirements/*.txt 是从 uv.lock 导出的，两边不能走样。

改了 pyproject.toml 的依赖以后：uv lock，再照每个 requirements 文件开头写的命令重新导出。
"""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
LOCK = {p["name"]: p["version"] for p in tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))["package"]
        if "version" in p}
_PIN = re.compile(r"^([A-Za-z0-9_.-]+)==([^ ;\\]+)", re.M)


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def test_llbot_reads_the_token_from_environment():
    script = (ROOT / "deploy/qq/llbot/llbot_start.sh").read_text(encoding="utf-8")
    assert "process.env.DFY_QQ_TOKEN" in script
    assert '"$DFY_QQ_TOKEN"' not in script


def test_voice_declares_readiness_probe():
    import yaml

    voice = yaml.safe_load((ROOT / "compose.yaml").read_text(encoding="utf-8"))["services"]["voice"]
    probe = " ".join(voice["healthcheck"]["test"])
    assert "/health" in probe and "ready" in probe


def _names(specs: list[str]) -> set[str]:
    return {_norm(re.split(r"[<>=!~;\[ ]", s, maxsplit=1)[0]) for s in specs}


def _pins(name: str) -> dict[str, str]:
    text = (ROOT / "deploy" / "requirements" / f"{name}.txt").read_text(encoding="utf-8")
    assert "--hash=sha256:" in text  # 镜像用 --require-hashes 装
    return {_norm(k): v for k, v in _PIN.findall(text)}


@pytest.mark.parametrize("image, wanted", [
    ("body", PYPROJECT["project"]["dependencies"] + PYPROJECT["project"]["optional-dependencies"]["dev"]),
    ("studio", PYPROJECT["dependency-groups"]["studio"]),
])
def test_requirements_are_exported_from_the_lock(image, wanted):
    pins = _pins(image)
    lock = {_norm(k): v for k, v in LOCK.items()}
    assert {k: v for k, v in pins.items() if lock.get(k) != v} == {}
    assert _names(wanted) - set(pins) == set()


def test_studio_does_not_install_the_body():
    assert "discord-py" not in _pins("studio")


def test_studio_solves_youtube_javascript():
    """油管要先跑一段 JavaScript 才给视频地址：yt-dlp 默认只用 deno，还要同版本的挑战脚本 yt-dlp-ejs。
    deno 往 stderr 写任何东西 yt-dlp 都当失败，工作室的镜像里关掉它的更新检查。逛的代码在工作室里跑。"""
    studio = _pins("studio")
    assert "deno" in studio and "yt-dlp-ejs" in studio
    assert "yt-dlp-ejs" in _pins("body")  # 本机真机试跑也要能解
    docker = (ROOT / "deploy" / "studio.Dockerfile").read_text(encoding="utf-8")
    assert "DENO_NO_UPDATE_CHECK=1" in docker


def test_studio_has_what_surfing_needs():
    """细看、听都要现截那几秒（plugins/video.py 的 Ffmpeg）：工作室的镜像里装着 ffmpeg；那个一直开着的浏览器
    要虚拟屏幕（xvfb）；逛、新闻的代码整个带在镜像里（第一次启动时拷进作品目录）。"""
    docker = (ROOT / "deploy" / "studio.Dockerfile").read_text(encoding="utf-8")
    assert "COPY plugins /opt/dfy/plugins" in docker and " xvfb " in docker
    apt = next(line for line in docker.splitlines() if "apt-get install" in line)
    assert " ffmpeg " in f" {apt} "


def test_package_discovery_takes_the_namespace_subpackages():
    """dfy 没有 __init__.py（命名空间包）：只写 packages = ["dfy"] 时非可编辑安装带不上 dfy.tools 和监视器的网页（审查 B20）。"""
    setuptools = PYPROJECT["tool"]["setuptools"]
    assert "dfy.*" in setuptools["packages"]["find"]["include"]
    assert "monitor.html" in setuptools["package-data"]["dfy"]
    assert (ROOT / "dfy" / "monitor.html").is_file()
