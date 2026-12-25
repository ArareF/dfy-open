"""客户端（client/）和身体（dfy/pet.py）对不对得上：形象包过身体真正的校验、协议常量两边一致、活动名身体真发得出来。

协议的文字版在 docs/桌宠客户端交接.md，这里只查写死在两边代码里的东西。镜像里没有 client/（.dockerignore），容器里跑就跳过。
"""

import json
import os
import re
import subprocess
from configparser import ConfigParser
from pathlib import Path

import pytest

from dfy import config
from dfy.core import labels as act
from dfy.organs.eyes import REFUSED_SAID as _REFUSED
from dfy.pet import PROTOCOL_VERSION, _sound_pcm, check_hello

REPO = Path(__file__).resolve().parent.parent
CLIENT = REPO / "client"

pytestmark = pytest.mark.skipif(not CLIENT.is_dir(), reason="这里没有 client/（镜像里不带）")

PACKS = sorted(CLIENT.glob("assets/characters/*/manifest.json")) if CLIENT.is_dir() else []
# 无界面跑客户端脚本用的 Godot（client/CLAUDE.md 的检查命令那个）；别的电脑用 DFY_GODOT 指
GODOT = Path(os.environ.get("DFY_GODOT", r"Godot_v4.7.2-stable_win64_console.exe"))
GODOT_TIMEOUT_SECONDS = 180


def manifest(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def protocol(script: str = "src/net/protocol.gd") -> dict[str, int | float | str]:
    """client/ 下一个脚本（默认 src/net/protocol.gd）里的整数、小数和字符串常量（数组、别的类型不读）。"""
    out: dict[str, int | float | str] = {}
    source = (CLIENT / script).read_text(encoding="utf-8")
    for name, value in re.findall(r"^const (\w+) := (.+?)\s*(?:#.*)?$", source, re.M):
        if value.startswith('"'):
            out[name] = value.strip('"')
        elif re.fullmatch(r"[\d *]+", value):
            n = 1
            for factor in value.split("*"):
                n *= int(factor)
            out[name] = n
        elif re.fullmatch(r"\d+\.\d+", value):
            out[name] = float(value)
    return out


def hello_actions(m: dict) -> dict:
    """和 client/src/avatar/character_pack.gd 的 hello_actions 同样地生成。"""
    return {kind: [{"name": item["name"]} | ({"about": item.get("about", "")} if kind == "pose" else {})
                   for item in m.get(kind, [])]
            for kind in config.PET_ACTION_KINDS}


def test_there_are_packs():
    assert {p.parent.name for p in PACKS} >= {"placeholder"}


@pytest.mark.parametrize("path", PACKS, ids=lambda p: p.parent.name)
def test_pack_passes_the_bodys_hello_check(path):
    hello = {"version": protocol()["VERSION"], "device": "书房电脑", "actions": hello_actions(manifest(path))}
    assert check_hello(hello) is None


@pytest.mark.parametrize("path", PACKS, ids=lambda p: p.parent.name)
def test_pack_files_exist(path):
    """manifest 指到的素材都在（搬家、改名漏文件时这里先发现）。"""
    m, pack = manifest(path), path.parent
    entries = [*m["states"].values()]
    for kind in config.PET_ACTION_KINDS:
        entries += m.get(kind, [])
    missing = [e["anim"] for e in entries if "anim" in e and not any((pack / e["anim"]).glob("*.png"))]
    missing += [f for e in entries for f in e.get("scene", {}).values() if not (pack / f).is_file()]
    rigs = [m[k] for k in ("rig",) if k in m] + [p["rig"] for p in m.get("postures", {}).values()]
    missing += [f for f in rigs if not (pack / f).is_file()]
    assert not missing


def test_every_scene_the_body_sends_has_its_room_pictures():
    """她不在那台时屋里画哪种样子由身体定（state 的 scene，dfy/core/labels.py）：每一种在客户端里白天、夜里各有一张图，
    客户端认的发呆那张就是身体没在干什么时给的那一种。形象包不再按活动配姿势（11-23：她在那台只有一个样子）。"""
    from dfy.core import labels
    house = CLIENT / "assets/ui/house"
    assert not [f"{s}_{t}" for s in labels.SCENES for t in ("day", "night") if not (house / f"room_{s}_{t}.webp").is_file()]
    style = (CLIENT / "src/ui/theme/ui_style.gd").read_text(encoding="utf-8")
    assert f'const ROOM_SCENE_IDLE := "{labels.SCENE_IDLE}"' in style
    assert all("activities" not in manifest(p) for p in PACKS)


def test_protocol_constants_match():
    p = protocol()
    assert p["VERSION"] == PROTOCOL_VERSION
    assert p["DEVICE_MAX_CHARS"] == config.PET_DEVICE_NAME_MAX
    assert p["SAY_MAX_CHARS"] == config.PET_SAY_MAX_CHARS
    assert p["SCENE_ID_MAX"] == config.PET_SCENE_ID_MAX
    assert p["SAY_AGO_MAX"] == config.PET_SAY_AGO_MAX
    assert p["LIMIT_PER_CATEGORY"] == config.PET_ACTION_CHOICES_MAX
    assert p["EXPRESSION_DEFAULT"] == config.PET_BASE_EXPRESSION
    assert p["SCREEN_MAX_BYTES"] == config.IMAGE_MAX_BYTES
    assert p["CLOSE_REPLACED_REASON"] == config.PET_REPLACED_REASON
    # 通话、一份、主图的大小：protocol.gd 里有这几个，两边对账
    assert p["MAIN_MAX_PIXELS"] == config.PET_MAIN_MAX_PIXELS
    assert p["SCENE_LINES_MAX"] == config.PET_SCENE_LINES_MAX
    assert p["SCENE_AGO_MAX"] == config.PET_SCENE_AGO_MAX
    assert p["SCENE_TEXT_MAX_CHARS"] == config.PET_SOUND_TEXT_MAX_CHARS  # 一份里一条字最多几个字
    assert (p["SOUND_FROM_ROOM"], p["SOUND_FROM_COMPUTER"]) == config.PET_SOUND_FROM  # 一段声音是哪一路录的（11-26）
    assert p["BOARD_MAX_PIXELS"] == config.BOARD_MAX_PIXELS  # 一份里的小图
    assert p["LOOK_TIMEOUT_SECONDS"] == config.PET_LOOK_TIMEOUT_SECONDS  # 身体要一份等多久
    assert p["ASK_BUSY_MAX"] == config.PET_ASK_BUSY_MAX and p["ASK_PER_MINUTE"] == config.PET_ASK_PER_MINUTE
    assert p["DROPPED_MAX"] == config.PET_DROPPED_MAX  # 插话后一次 dropped 最多报几段
    assert p["SPOKEN_GRACE_SECONDS"] == config.PET_SPOKEN_GRACE_SECONDS  # 放完一段最多再等几秒回"说了"
    # 宽高比（小数，上面的解析读得到）：主图、小图客户端缩的时候守着
    assert (p["MAIN_ASPECT_MIN"], p["MAIN_ASPECT_MAX"]) == pytest.approx(config.PET_MAIN_ASPECT, rel=1e-3)
    assert (p["BOARD_ASPECT_MIN"], p["BOARD_ASPECT_MAX"]) == pytest.approx(config.PET_BOARD_ASPECT, rel=1e-3)
    assert p["VOICE_FORMAT"] == config.PET_VOICE_FORMAT  # 她的语音（身体念）
    assert p["SOUND_RATE"] == config.PET_SOUND_RATE  # 交给身体写字的那一段声音（ask 的 write_sound）
    assert p["SOUND_MAX_SECONDS"] == config.PET_SOUND_MAX_SECONDS
    # 一段前面多留的那一点、一小块的零头：身体给的余量要容得下；一段转成 base64 还放得进一条消息
    mic = {k: float(v) for k, v in re.findall(r"^const (MIC_(?:PAD|BLOCK)_SECONDS) := ([\d.]+)",
                                               (CLIENT / "src/ui/theme/ui_style.gd").read_text(encoding="utf-8"), re.M)}
    assert mic["MIC_PAD_SECONDS"] + mic["MIC_BLOCK_SECONDS"] <= config.PET_SOUND_SLACK_SECONDS
    assert ((config.PET_SOUND_MAX_SECONDS + config.PET_SOUND_SLACK_SECONDS) * config.PET_SOUND_RATE * 2 * 4 // 3
            < config.PET_MESSAGE_MAX_BYTES)
    assert p["UPDATE_ROUTE"] == config.CLIENT_RELEASE_ROUTE  # 检查更新走监视器的发布目录
    assert p["UPDATE_MANIFEST"] == config.CLIENT_RELEASE_MANIFEST
    assert p["UPDATE_MANIFEST_PHONE"] == config.CLIENT_RELEASE_MANIFEST_PHONE
    assert {p[k] for k in p if k.startswith("CAT_")} == set(config.PET_ACTION_KINDS)
    assert {p[k] for k in p if k.startswith("REFUSED_")} == set(_REFUSED) == set(config.PET_REFUSED)
    assert config.PET_REFUSED_UNKNOWN in config.PET_REFUSED
    assert {p[k] for k in p if k.startswith("GIVE_")} == set(config.PET_GIVE_IMAGES)  # 他那头给的画面（give）
    assert {p[k] for k in p if k.startswith("WHY_")} == set(config.PET_SCENE_WHY)  # 一份为什么送（scene 的 why）
    assert (p["CALL_MIN_GAP"], p["CALL_MAX_GAP"]) == config.FACE_FOCUS[config.FACE_FOCUS_DEFAULT]  # call 没带节奏时用的那一档
    assert p["POINT_SECONDS"] == config.PET_POINT_SECONDS  # 框出一块不说几秒时停多久（身体总会带上，客户端兜底用）


def test_preview_boards_fit_what_the_body_describes():
    """插件拼的进度预览一张最多几格（打开视频 PREVIEW_BOARD_CELLS、指定几秒 FRAME_MAX_TIMES），不能超过身体认的格数
    （config.SURF_BOARD_CELLS_MAX，超了说明就是空的）。"""
    from plugins import video
    assert max(video.PREVIEW_BOARD_CELLS, video.FRAME_MAX_TIMES) <= config.SURF_BOARD_CELLS_MAX


# 协议第 2 版身体收发的消息（交接文档）：客户端→身体、身体→客户端
BODY_TAKES = {"hello", "presence", "privacy", "say", "knock", "give", "history", "ask", "scene", "spoken", "dropped"}
BODY_SENDS = {"ack", "here", "state", "typing", "bubble", "hush", "call", "look", "saw", "knock_result", "pose", "point",
              "answer", "rejected", "history"}


def test_message_types_are_the_same_on_both_sides():
    """两边认的消息是同一套（第 2 版）：客户端 protocol.gd 的 T_* 正好是身体收发的这些，身体的代码里每一种都有。
    只查一个方向时，客户端还留着的旧消息（sound、look 这类名字身体另有用处）能混过去。"""
    source = (REPO / "dfy/pet.py").read_text(encoding="utf-8")
    assert all(f'"{t}"' in source for t in BODY_TAKES | BODY_SENDS)
    p = protocol()
    assert {p[k] for k in p if k.startswith("T_")} == BODY_TAKES | BODY_SENDS


@pytest.mark.skipif(not GODOT.is_file(), reason="这台电脑上没有无界面跑客户端的 Godot")
def test_mic_segments_pass_the_bodys_check(tmp_path):
    """客户端切出来的声音的段（client/tests/mic_segments.gd：说完一句的、一直有声音到上限的），第 2 版起作为
    ask 的 write_sound 交给身体写字：交给身体真正的 _sound_pcm，都收，长度不超过上限加余量。切段的规矩那边自己核对。"""
    out = tmp_path / "sounds.jsonl"
    run = subprocess.run([str(GODOT), "--headless", "--path", str(CLIENT), "--log-file", str(tmp_path / "godot.log"),
                          "--script", "tests/mic_segments.gd", "--", str(out)],
                         capture_output=True, timeout=GODOT_TIMEOUT_SECONDS)
    assert run.returncode == 0 and out.is_file(), (run.stdout + run.stderr).decode("utf-8", "replace")[-3000:]
    seconds = []
    for line in out.read_text(encoding="utf-8").splitlines():
        msg = json.loads(line)
        assert msg["type"] == "ask" and msg["what"] == "write_sound"
        seconds.append(len(_sound_pcm(msg)) / (config.PET_SOUND_RATE * 2))
    assert len(seconds) == 4 and max(seconds) == config.PET_SOUND_MAX_SECONDS, seconds


def test_phone_summary_reads_what_the_monitor_serves():
    """手机端的摘要页（11-21）不走通道，直接要监视器网页用的那份数据和她的静帧：路径两边一样，手机自己认的那几张图监视器都有。"""
    from dfy import monitor
    p = protocol()
    assert f'"{p["VITALS_ROUTE"]}"' in Path(monitor.__file__).read_text(encoding="utf-8")
    assert p["PET_ROUTE"] == monitor._PET_ROUTE
    assert monitor._PET_FILE.fullmatch("rest_day" + p["PET_EXT"]) and monitor._PET_FILE.fullmatch("avatar" + p["PET_EXT"])
    vitals = (CLIENT / "src/net/vitals.gd").read_text(encoding="utf-8")
    fixed = set(re.findall(r'^const SCENE_[A-Z]+ := "([a-z]+)"', vitals, re.M))
    assert fixed and fixed <= set(act.SCENES) | {"house"}


def test_the_monitor_has_a_picture_for_every_scene():
    """监视器和手机摘要页上她的那一块：屋里每种样子（act.SCENES，身体随报告给 activity.scene）和房子外面
    白天、夜里各一张，没有别的旧图（头像除外）；首屏和摘要页的圆体字两档各一份，客户端里打包的是同一份。"""
    from dfy import monitor
    want = {f"{s}_{t}" for s in (*act.SCENES, "house") for t in ("day", "night")}
    assert {f.stem for f in monitor.PET.glob("*.webp")} == want | {"avatar"}
    fonts = {f.name: f.read_bytes() for f in monitor.PET.glob("*.woff")}
    assert set(fonts) == {"rounded_bold.woff", "rounded_heavy.woff"}
    for name, data in fonts.items():
        assert (CLIENT / "assets/fonts" / name).read_bytes() == data, f"{name} 两边不是同一份"


def test_android_export_excludes_desktop_art_and_names_the_app():
    presets = ConfigParser(interpolation=None)
    presets.read(CLIENT / "export_presets.cfg", encoding="utf-8")
    mobile = next(section for section in presets if presets[section].get("platform") == '"Android"')
    excluded = json.loads(presets[mobile]["exclude_filter"]).split(", ")
    # 手机不带桌面的图和聊天列的圆体；摘要页自己的圆体字（rounded_*）要带上，所以不能把整个字体目录排除掉
    assert {"assets/ui/house/*", "assets/fonts/maoken_tangyuan.*"} <= set(excluded)
    assert "assets/fonts/*" not in excluded
    desktop = next(section for section in presets if presets[section].get("platform") == '"Windows Desktop"')
    assert {"assets/ui/eye_home/*", "assets/fonts/rounded_*"} <= set(json.loads(presets[desktop]["exclude_filter"]).split(", "))
    assert presets[f"{mobile}.options"]["package/name"] == '"dfy_client"'
