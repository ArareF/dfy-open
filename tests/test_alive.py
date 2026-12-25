from datetime import timedelta

from dfy import alive, config
from dfy import events as ev
from dfy.__main__ import live
from dfy.simworld import local

from .conftest import DAY, AwakeRig

NOW = local(DAY, "10:00")


def test_alive_signal_goes_stale(tmp_path):
    path = tmp_path / "body-alive"
    assert not alive.fresh(NOW, path)  # 还没写过
    alive.beat(NOW, path)
    assert alive.fresh(NOW + config.ALIVE_STALE, path)
    assert not alive.fresh(NOW + config.ALIVE_STALE + timedelta(seconds=1), path)
    path.write_text("坏了", encoding="utf-8")
    assert not alive.fresh(NOW, path)


def test_live_boots_then_beats_while_running(tmp_path):
    rig = AwakeRig(local(DAY, "06:50"), client=False)  # 要看档案第一条是 boot：不预先记客户端连着
    path = tmp_path / "body-alive"
    until = local(DAY, "08:00")
    live(rig.awake, rig.clock, until=until, alive_path=path)
    assert rig.events()[0].kind == ev.BOOT
    assert rig.events(ev.TURN)  # 主循环真的跑了
    assert alive.fresh(until, path)


def test_one_model_call_cannot_outlast_the_signal():
    """一次模型调用（或搜索 / 抓取）期间不写事件、存活信号不刷新：最坏约两倍时限（llm._post、web.Web._post），
    加上节流也得短于过期时间，不然慢一点的一轮就会被健康检查当成卡死杀掉。"""
    worst = 2 * max([*config.LLM_DEADLINES.values(), config.JEV_DEADLINE_SECONDS, config.WEB_DEADLINE_SECONDS])
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_listening_cannot_outlast_the_signal():
    """listen 取完文件以后到记下 listen 之间不写事件：两遍 ffmpeg（解开、转 opus）、两次请求（盲听、对照），
    再加一次分类模型（11-08，dfy/tags.py）。"""
    worst = 2 * config.EAR_FFMPEG_SECONDS + 2 * config.EAR_DEADLINE_SECONDS + config.TAGS_TIMEOUT_SECONDS
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_listening_to_a_group_voice_cannot_outlast_the_signal():
    """「群·听」时主循环等着聊天软件取下来、听写完：等到 GROUP_HEAR_TIMEOUT_SECONDS 就照实说没听成。"""
    assert timedelta(seconds=config.GROUP_HEAR_TIMEOUT_SECONDS) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_looking_at_an_animation_cannot_outlast_the_signal():
    """看他发的一张动图、视频：解开拼分镜（视频先探测再扫；动图扫一遍、挑中的再解一遍，各有墙钟时限），
    拼图本身不设时限按余量算，接着两次看图模型调用（Claude 没成退回 flash，各最坏约两倍时限），这期间都不写事件。"""
    video = config.ANIMATION_DECODE_TIMEOUT_SECONDS + config.ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS
    still = 2 * config.ANIMATION_SCAN_SECONDS
    worst = max(video, still) + config.ANIMATION_BOARD_SLACK_SECONDS + 2 * 2 * config.LLM_DEADLINES["look"]
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_animations_in_one_web_result_cannot_outlast_the_signal():
    """网页工具一次交回好几张动图（dfy/tools/external.py 的 _showing）：记下 plugin_io 以后到记 tool_result 之间不写事件。
    一批有总预算 ANIMATION_BATCH_SECONDS（从开始解算），到点前开始的那一张再解一张的时间（同上），加拼图余量。"""
    one = max(config.ANIMATION_DECODE_TIMEOUT_SECONDS + config.ANIMATION_VIDEO_SCAN_TIMEOUT_SECONDS,
              2 * config.ANIMATION_SCAN_SECONDS)
    worst = config.ANIMATION_BATCH_SECONDS + one + config.ANIMATION_BOARD_SLACK_SECONDS
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_one_plugin_call_cannot_outlast_the_signal():
    """调一次插件（先建会话再调，最坏约两倍等待）期间也不写事件：工作室的自制工具最多跑两分钟（10-29），
    身体等它的时限放长了，也还得短于过期时间。"""
    worst = 2 * max(config.PLUGIN_TIMEOUT_SECONDS, *config.PLUGIN_TIMEOUTS.values())
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_drawing_cannot_outlast_the_signal():
    """画画按序顺延，每家失败当场记一条 draw（自动刷新存活信号）；只要单家最坏等待加节流短于 ALIVE_STALE 就不会误杀。"""
    codex_slack = 3  # dfy/codex.py 的套接字超时宽限
    worst = max(p["deadline"] + (codex_slack if p["api"] == "codex" else 0) for p in config.DRAW_PAINTERS.values())
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE


def test_reading_one_part_aloud_cannot_outlast_the_signal():
    """语音模式下真发那一刻才念（dfy/outbox.py）：念的那一段主循环停着、不写事件，最坏约两倍时限（同模型调用）。
    等那台回"说了"不算：那是主循环闲着等（截止由 PET_SPOKEN_GRACE_SECONDS 定），照常刷新信号。"""
    worst = 2 * config.VOICE_DEADLINE_SECONDS
    assert timedelta(seconds=worst) + config.ALIVE_THROTTLE < config.ALIVE_STALE
