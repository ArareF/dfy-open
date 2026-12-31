"""在已经装好依赖的 Windows 开发机打包，发布目录不需要安装环境。"""
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from PIL import Image

ROOT = Path(__file__).resolve().parent
GODOT = os.environ.get("GODOT", "godot")
ISCC = Path(os.environ["LOCALAPPDATA"], "Programs/Inno Setup 6/ISCC.exe")


def native():
    build = ROOT / "build"
    build.mkdir(exist_ok=True)
    (build / ".gdignore").touch()
    vswhere = Path("C:/Program Files (x86)/Microsoft Visual Studio/Installer/vswhere.exe")
    vs = subprocess.check_output([str(vswhere), "-latest", "-property", "installationPath"], text=True).strip()
    vcvars = Path(vs) / "VC/Auxiliary/Build/vcvars64.bat"
    command = f'call "{vcvars}" >nul && cl /nologo /std:c++17 /EHsc /O2 /MT /utf-8 /c ../ears/native.cpp && link /nologo native.obj /out:native.exe user32.lib ole32.lib uuid.lib mmdevapi.lib'
    subprocess.run(command, shell=True, cwd=build, env=os.environ | {"TEMP": str(build), "TMP": str(build)}, check=True)
    # 运行中的进程继续用旧文件，下一次启动加载新版本。
    target = ROOT / "ears/native.exe"
    if target.exists():
        target.replace(build / "previous-native.exe")
    shutil.copyfile(build / "native.exe", target)


def bundle():
    destination = ROOT / "dist/winter"
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True)
    (ROOT / "dist/.gdignore").touch()
    Image.open(ROOT / "assets/icon.png").save(ROOT / "build/winter.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
    environment = os.environ | {"TEMP": str(ROOT / "build"), "TMP": str(ROOT / "build")}
    subprocess.run([str(GODOT), "--headless", "--path", str(ROOT), "--import"], env=environment, check=True)
    subprocess.run([str(GODOT), "--headless", "--path", str(ROOT), "--export-release", "Windows", str(destination / "winter.exe")], env=environment, check=True)
    required = [destination / "winter.exe", destination / "winter.pck"]
    if any(not path.is_file() or not path.stat().st_size for path in required):
        raise OSError("导出缺少程序或资源包")
    ears = destination / "ears"
    ears.mkdir(exist_ok=True)
    for source in (ROOT / "ears").glob("*.py"):
        shutil.copyfile(source, ears / source.name)
    shutil.copyfile(ROOT / "ears/native.exe", ears / "native.exe")
    shutil.copyfile(shutil.which("ffmpeg"), ears / "ffmpeg.exe")
    version = time.strftime("%Y.%m.%d.%H%M")
    config = json.loads((ROOT / "ears/config.json").read_text(encoding="utf-8")) | {"version": version}
    (ears / "config.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    python = ears / "python"
    python.mkdir(exist_ok=True)
    base = Path(sys.base_prefix)
    for source in [base / "python.exe", *base.glob("*.dll")]:
        shutil.copyfile(source, python / source.name)
    shutil.copytree(base / "DLLs", python / "DLLs", dirs_exist_ok=True)
    shutil.copytree(base / "Lib", python / "Lib", dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("site-packages", "__pycache__", "test", "tests", "idlelib", "tkinter", "ensurepip"))
    packages = python / "site-packages"
    packages.mkdir(exist_ok=True)
    for name in ("Pillow", "httpx", "httpcore", "anyio", "certifi", "idna", "h11", "typing_extensions", "websockets",
                 "livekit", "protobuf", "aiofiles", "numpy", "onnxruntime", "flatbuffers", "packaging", "faster-whisper"):
        dist = importlib.metadata.distribution(name)
        for file in dist.files:
            if ".." in file.parts or "__pycache__" in file.parts:
                continue
            # 只取离线人声检测模型及许可，不打包听写引擎。
            if name == "faster-whisper" and file.name not in ("silero_vad_v6.onnx", "LICENSE"):
                continue
            target = packages / file
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(file), target)
    (python / f"python{sys.version_info.major}{sys.version_info.minor}._pth").write_text(".\n..\nDLLs\nLib\nsite-packages\nimport site\n")
    (destination / "files.json").write_text(json.dumps([p.relative_to(destination).as_posix()
        for p in destination.rglob("*") if p.is_file() and p.name != "files.json"]), encoding="utf-8")
    shutil.make_archive(str(ROOT / "dist" / f"winter-{version}"), "zip", destination)
    installer(version)


def installer(version):
    """头一次装用的安装程序。压缩包留给客户端自己更新用。"""
    subprocess.run([str(ISCC), "/Qp", f"/DAppVersion={version}", str(ROOT / "installer.iss")], check=True)


if __name__ == "__main__":
    # 只改了录音、截屏那半边，加 --native 就只编帮手
    native()
    if "--native" not in sys.argv:
        bundle()
