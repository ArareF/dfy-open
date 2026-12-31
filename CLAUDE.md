# dfy

这是公开的快照，先看 [README.md](README.md)。

## 东西在哪

- `架构/新架构.json`：架构图，每个模块谈定了什么写在它的「细节」（`note`）里。格式见 `docs/画板.md` 的「文件」一节。改一块之前先读它的细节，数字以 `dfy/config.py` 为准。
- `dfy/`：她。各块在 `world.py` 里接到一起，怎么往上接看 `docs/地基.md`。`python -m dfy` 开起来，要先照 `.env.example` 写 `.env`。
- `dfy/monitor/`：监视器网页，单独一个进程，`python -m dfy.monitor`。
- `sandbox/`：她的沙盒，单独一个进程。看门的在 `dfy/exit/`。给她做工具看 `docs/工具怎么写.md`。
- `coder/`：替她写代码的 Codex 那一头，单独一个进程。
- `docs/客户端协议.md`：电脑、手机怎么跟她说话。`scripts/fake_server.py` 起一个假的她，给客户端联调。
- `client/desktop/`、`client/phone/`：各看自己的 README。
- `deploy/`：服务器上怎么开，步骤在 `docs/部署.md`。
- `tests/`：一块一个文件，`.venv/Scripts/python -m pytest -q tests/test_哪块.py`，用假模型，不花钱。
- `scripts/rehearse.py`：从头到尾走一遍。动了接线就跑它。

## 约束

- 模块自己保持普通，受什么控制就从外面接条件进来。
- 她漏了、错了，先查是哪一段没接好，从那儿改，别往她眼前加提醒和用法说明。
- 换行用 LF。`data/`、`.env` 不提交。
