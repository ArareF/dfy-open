"""他私信发来的文件（不是图、视频、语音的那些）：到的时候下载，原样按 sha256 存进图片目录的 files/，跟着每日备份；
事件表里只记引用（message_in 的 files：name 原来的文件名、file 存成的文件名、bytes 大小）。身体不打开它，
她想看就用 his_to_studio 放进工作室（dfy/tools/voice.py），用自己的程序打开。最大 config.RECEIVED_FILE_MAX_BYTES。
"""

from pathlib import Path

from .files import keep_original, original_path

FILES = "files"  # 图片目录下放他发的文件的子目录


def save(data: bytes, name: str, root: Path) -> dict:
    """存一个文件（root 是图片目录），返回记进 message_in 的那一项。"""
    return {"name": name, "file": keep_original(data, name, root / FILES, ".bin"), "bytes": len(data)}


def path_of(entry: dict, root: Path) -> Path:
    return original_path(entry, root / FILES, "文件")


def line(name: str, why: str = "") -> str:
    """正文里说他发了一个文件的那句；why 是没收下的原因（群里的是"打不开"）。QQ 同用。"""
    return f"（发了一个文件「{name}」{'，' + why if why else ''}）"
