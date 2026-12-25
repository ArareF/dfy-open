# dfy：一个自己活着的存在

这是公开的快照，先看 [README.md](README.md)。

## 文档

- `AI伴侣 架构设计（完整版）.md`：设计文档，冲突时以它为准。
- `docs/代码地图.md`：每个子系统的代码在哪、现在怎么走。
- `docs/部署.md`：服务器、`.env` 要填什么、各个服务怎么起。
- `docs/桌宠客户端交接.md`：身体和客户端之间唯一的一份协议。客户端自己的说明在 `client/CLAUDE.md`。
- `docs/新框架/框架图.html`、`docs/新框架/工具协议.html`：框架图，以及身体和工具之间怎么说话。

## 约束

- 事件表只追加。状态是它的折叠，只经 `recorder.Recorder` 写入。
- 时钟一律注入（`dfy/clock.py`），生活时区在 `dfy/config.py`。
- 新加一样感官就写一个器官，别往 `dfy/core/life.py` 里长。新加工具要在 `dfy/core/cards.py` 的 `BODY` 里归进一块（`tests/test_abilities.py` 对账）。
- 有几处提示词的问法是拿真对话、真画面比出来的（代码地图里标着），改之前先重新比。
- 写给她的话是她自己身上的事：不出现"身体"这个角色，人称用"我"，不加括号补丁和解说。
- 改协议时，身体和客户端在同一个提交里改。
- 改依赖后 `uv lock`，再按 `deploy/requirements/*.txt` 开头写的命令重新导出。
- 换行统一用 LF。运行时数据（`data/`、`*.db`）、`.env` 和自己写的种子不要提交。

## 怎么跑

- 环境：`uv venv` 后 `uv pip install -e .[dev]`。Windows 终端打印中文要设 `PYTHONIOENCODING=utf-8`。
- 测试：`.venv/Scripts/python -m pytest`。用假模型，不出网、不花钱。有一批只在 Linux 上过得了。
- 模拟一天：`scripts/simulate_day.py`，加 `--real` 才真调模型。
