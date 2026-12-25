r"""发桌宠客户端的新版（11-08）：导出 → 打安装包 → 传到服务器的发布目录，各台电脑上装好的客户端启动时检查更新、装上。

在他的 Windows 电脑上跑（要 Godot 4.7.2 和它的 Windows 导出模板、Inno Setup 6，ssh 免密连服务器）：

    python scripts/release_client.py              # 桌面和手机都出包并上传
    python scripts/release_client.py --only phone # 只发手机端（desktop 是只发桌面）
    python scripts/release_client.py --no-upload  # 只出包，安装包在 build/client-setup/、build/client-android/

版本号是"日期-提交号"，client/ 有没提交的改动时不发（加 --dirty 才发，版本号带 -dirty，只用来试）。
第一次装：把 build/client-setup/ 里的安装包拷到那台电脑上双击；之后都是它自己更新。
发布目录在服务器的 ~/dfy/client-releases（compose 只读挂进监视器，在 https://机器名/client/ 下给），留最近几个安装包。
Godot 可用 DFY_GODOT 指向 console 版可执行文件，服务器可用 DFY_CLIENT_RELEASE_SERVER 指定 SSH 地址。

手机端（11-21）：同一个工程的安卓导出，出的是调试包（要 4.7.2 的安卓导出模板，安卓 SDK 和 JDK 17 配在 Godot 的编辑器设置里），
清单另一份（latest-phone.json）。签名用这台电脑上 Godot 的调试签名（%APPDATA%\Godot\keystores\debug.keystore）：
安卓只让同一个签名的包覆盖安装，这个文件没了或换一台电脑发版，手机上要卸掉重装一次、重填设置。
手机第一次装（或原来装的是手动导出的包）：adb install -r build/client-android/ 里那个带版本号的 apk，之后它启动时自己检查。
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dfy import config  # noqa: E402

ROOT = config.ROOT
CLIENT = ROOT / "client"
GODOT = Path(os.environ.get("DFY_GODOT", r"Godot_v4.7.2-stable_win64_console.exe"))
ISCC = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Inno Setup 6" / "ISCC.exe"
ISS = CLIENT / "installer" / "dfy_client.iss"
PRESET = "Windows Desktop"  # client/export_presets.cfg
APP = "dfy_client"          # 和安装包配方里的 AppName 一致：安装包叫 dfy_client-setup-<版本>.exe
EXPORT_DIR = ROOT / "build" / "client"
SETUP_DIR = ROOT / "build" / "client-setup"
PHONE_PRESET = "Android"
PHONE_APP = "dfy_client_eye"  # 手机的安装包叫 dfy_client_eye-<版本>.apk
PHONE_DIR = ROOT / "build" / "client-android"
PHONE_VERSION_FILE = CLIENT / "release_version.txt"  # 和 client/src/app/updater.gd 的 VERSION_RES 一致；只在导出那一会儿有
TMP_DIR = ROOT / "build" / "tmp"
VERSION_FILE = "version.txt"  # 和 client/src/app/updater.gd 的 VERSION_FILE 一致
EARS_DIR = "ears"  # 和 client/src/ui/theme/ui_style.gd 的 EARS_INSTALLED_DIR 一致
EARS_FILES = ("ears.py", "loopback.py", "pyproject.toml", "uv.lock")
EARS_PYTHON = "3.12"      # 和 client/ears/pyproject.toml 的 requires-python 一致
EARS_PYTHON_DIR = "python"  # 和 client/src/senses/ears.gd 的 BUNDLED_PYTHON 一致
SERVER = os.environ.get("DFY_CLIENT_RELEASE_SERVER", "user@your-server")
REMOTE_DIR = "dfy/client-releases"  # 相对 user 的家目录，即部署检出 ~/dfy 下
KEEP = 3  # 服务器上留几个安装包


def run(cmd: list, **kw) -> subprocess.CompletedProcess:
    print("$", " ".join(str(c) for c in cmd), flush=True)
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, text=True).stdout.strip()


def version(dirty_ok: bool) -> str:
    dirty = git("status", "--porcelain", "--", "client") != ""
    if dirty and not dirty_ok:
        sys.exit("client/ 有没提交的改动：先提交（版本号是提交号），只想试一下就加 --dirty")
    v = f"{datetime.now(config.LIFE_TZ):%Y%m%d}-{git('rev-parse', '--short', 'HEAD')}"
    return v + "-dirty" if dirty else v


def export(v: str) -> None:
    shutil.rmtree(EXPORT_DIR, ignore_errors=True)
    EXPORT_DIR.mkdir(parents=True)
    exe = EXPORT_DIR / f"{APP}.exe"
    # Godot 先把 project.binary 写到临时目录再装进数据包，写不进去（11-09：沙盒里的系统 Temp）也照样导出成功，
    # 装好的版本就打不开（not ECFG）。临时目录固定放在 build/ 下
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TMP": str(TMP_DIR), "TEMP": str(TMP_DIR)}
    run([GODOT, "--headless", "--path", CLIENT, "--export-release", PRESET, exe], env=env)
    # Godot 导出失败时也可能返回 0。桌面预设不嵌入资源包，形象还要用到 p2l 扩展。
    for required in (exe.name, exe.with_suffix(".pck").name, "**/p2l_godot.dll"):
        if not any(p.is_file() and p.stat().st_size for p in EXPORT_DIR.glob(required)):
            sys.exit(f"导出失败：{required} 缺失或为空")
    (EXPORT_DIR / VERSION_FILE).write_text(v, encoding="utf-8")
    ears()


def ears() -> None:
    """耳朵不进数据包：工程文件、本机的 uv 和一份 Python 放在 exe 旁边，装好的客户端第一次要听时自己 uv sync（client/src/senses/ears.gd）。"""
    uv = shutil.which("uv")
    if uv is None:
        sys.exit("没找到 uv：耳朵要靠它装环境")
    dest = EXPORT_DIR / EARS_DIR
    dest.mkdir()
    for name in EARS_FILES:
        shutil.copy2(CLIENT / "ears" / name, dest / name)
    shutil.copy2(uv, dest / "uv.exe")
    bundled_python(uv, dest / EARS_PYTHON_DIR)


def bundled_python(uv: str, dest: Path) -> None:
    """在本机让 uv 装一份 Python，只拷真正的版本目录（uv 另建的 cpython-3.12-… 是目录联接，不拷）。
    11-09：客户端那边让 uv 自己下 Python 时，有的电脑走不了 uv 建的联接（RedirectionGuard，os error 448），耳朵装不上。"""
    tmp = TMP_DIR / "python"
    shutil.rmtree(tmp, ignore_errors=True)
    run([uv, "python", "install", EARS_PYTHON, "--install-dir", tmp, "--no-bin", "--no-registry", "--no-cache"],
        env={**os.environ, "TMP": str(TMP_DIR), "TEMP": str(TMP_DIR)})
    found = [d for d in tmp.glob(f"cpython-{EARS_PYTHON}.*-windows-x86_64-none") if d.is_dir() and not d.is_junction()]
    if len(found) != 1:
        sys.exit(f"没找到装好的 Python {EARS_PYTHON}：{found}")
    shutil.copytree(found[0], dest)


def package(v: str) -> Path:
    SETUP_DIR.mkdir(parents=True, exist_ok=True)
    run([ISCC, "/Q", f"/DAppVersion={v}", f"/DSourceDir={EXPORT_DIR}", f"/O{SETUP_DIR}", ISS])
    setup = SETUP_DIR / f"{APP}-setup-{v}.exe"
    if not setup.is_file() or not setup.stat().st_size:
        sys.exit(f"打包失败：{setup} 缺失或为空")
    return setup


def phone(v: str) -> Path:
    """手机的安装包。版本号写进包里，导出完就删：手动导出的调试包里没有它，装上以后不检查更新、不会被发布的那版盖掉。"""
    PHONE_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    apk = PHONE_DIR / f"{PHONE_APP}-{v}.apk"
    apk.unlink(missing_ok=True)
    env = {**os.environ, "TMP": str(TMP_DIR), "TEMP": str(TMP_DIR)}
    PHONE_VERSION_FILE.write_text(v, encoding="utf-8")
    try:
        run([GODOT, "--headless", "--path", CLIENT, "--export-debug", PHONE_PRESET, apk], env=env)
    finally:
        PHONE_VERSION_FILE.unlink()
    if not apk.is_file() or not apk.stat().st_size:
        sys.exit(f"导出失败：{apk} 缺失或为空")
    return apk


def manifest(v: str, setup: Path, name: str) -> Path:
    data = {"version": v, "file": setup.name, "sha256": hashlib.sha256(setup.read_bytes()).hexdigest(),
            "size": setup.stat().st_size}
    path = setup.parent / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def upload(setup: Path, latest: Path, stem: str) -> None:
    """两份都传完才依次换上安装包和清单。同版本重发途中断开也不会截断正在提供的安装包。"""
    pending = f".{setup.name}.tmp"
    manifest_tmp = f".{setup.name}.json.tmp"
    run(["ssh", SERVER, f"mkdir -p {REMOTE_DIR}"])
    run(["scp", "-q", setup, f"{SERVER}:{REMOTE_DIR}/{pending}"])
    run(["scp", "-q", latest, f"{SERVER}:{REMOTE_DIR}/{manifest_tmp}"])
    run(["ssh", SERVER, f"cd {REMOTE_DIR} && mv {pending} {setup.name} && mv {manifest_tmp} {latest.name}"
                        f" && ls -t {stem}-*{setup.suffix} | tail -n +{KEEP + 1} | xargs -r rm --"])


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--only", choices=("desktop", "phone"), help="只发桌面或只发手机端；不写就都发")
    ap.add_argument("--no-upload", action="store_true", help="只出包，不传服务器")
    ap.add_argument("--dirty", action="store_true", help="client/ 有没提交的改动也发（只用来试）")
    a = ap.parse_args()
    v = version(a.dirty)
    print(f"版本 {v}")
    made = []
    if a.only != "phone":
        export(v)
        made.append((package(v), config.CLIENT_RELEASE_MANIFEST, f"{APP}-setup"))
    if a.only != "desktop":
        made.append((phone(v), config.CLIENT_RELEASE_MANIFEST_PHONE, PHONE_APP))
    for setup, name, stem in made:
        latest = manifest(v, setup, name)
        print(f"安装包 {setup}（{setup.stat().st_size // 1024 // 1024} MB）")
        if not a.no_upload:
            upload(setup, latest, stem)
    if not a.no_upload:
        print(f"已发布 {v}：装好的客户端下次启动就会装上（桌面右键菜单还有「检查更新」；手机上要点一下系统的安装确认）")


if __name__ == "__main__":
    main()
