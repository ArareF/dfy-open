"""各家推荐：定时把 B 站、油管、X 首页上新出现的标题记下来。心跳时身体来取，她想点开时用「逛·看推荐」。"""

NAME = "各家推荐"
STATE = "工具/状态/picks.json"  # 作品目录里记在哪
POLL_MINUTES = 60
POLL_COMMAND = "cd 工具 && PYTHONPATH=/opt/dfy:. /opt/venv/bin/python -P -m picks poll"
