#!/bin/bash
# 安全自动更新服务器 coder 容器里的 @openai/codex：
# 1. 仅在有新版本且 coder 空闲时构建候选镜像；
# 2. 对候选镜像做 coder/worker.py 关键参数与特性自检；
# 3. 通过后备份旧镜像 dfy-coder:prev 再平滑切换；失败自动回滚。
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "请用 root / sudo 运行：sudo bash /srv/dfy/deploy/update_codex.sh"
  exit 1
fi

exec 9>/tmp/dfy-codex-update.lock
if ! flock -n 9; then
  echo "[$(date '+%F %T')] 已有更新进程在运行，跳过。"
  exit 0
fi

cd /srv/dfy
compose=(docker compose --env-file .env -f deploy/compose.yaml)
log() { echo "[$(date '+%F %T')] $*"; }

current=$(docker exec dfy-coder-1 codex --version 2>/dev/null | awk '{print $NF}' || true)
latest=$(python3 - <<'PY'
import json, urllib.request
with urllib.request.urlopen("https://registry.npmjs.org/@openai/codex/latest", timeout=15) as r:
    print(json.load(r)["version"].strip())
PY
)

if [[ -z "$latest" ]]; then
  log "FAIL 查询 npm 最新 @openai/codex 版本失败。"
  exit 1
fi

if [[ "$current" == "$latest" ]]; then
  log "OK   Codex 已是最新 ($current)，跳过。"
  exit 0
fi

# 检查 coder 当前是否有正在执行的 codex 子进程，避免中途打断画画/作曲/写代码。
busy=$(docker exec -i dfy-coder-1 python - <<'PY'
import glob, os
me = os.getpid()
def cmd(path):
    try:
        return open(path, "rb").read()
    except OSError:
        return b""
found = [p for p in glob.glob("/proc/[0-9]*/cmdline") if int(p.split("/")[2]) != me and b"codex" in cmd(p)]
print(len(found))
PY
)
if [[ "${busy:-0}" -gt 0 ]]; then
  log "SKIP coder 当前正忙（$busy 个 codex 进程），推迟到下次。"
  exit 0
fi

candidate="dfy-coder:candidate-${latest}"
log "RUN  发现新版本：${current:-unknown} -> ${latest}，开始构建候选镜像 ${candidate}"
BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker build \
  --target coder \
  --build-arg "CODEX_VERSION=${latest}" \
  -f deploy/Dockerfile \
  -t "$candidate" .

log "TEST 对 ${candidate} 进行 worker.py 参数与特性兼容性自检..."
if ! docker run --rm -i --network none "$candidate" python - "$latest" <<'PY'
import re, subprocess, sys

expected = sys.argv[1]
ver = subprocess.check_output(["codex", "--version"], text=True).strip()
assert expected in ver, f"version mismatch: got {ver!r}, expected {expected!r}"

help_exec = subprocess.check_output(["codex", "exec", "--help"], text=True)
required_flags = (
    "--sandbox", "--no-read-memories", "--ignore-user-config", "--ignore-rules",
    "--skip-git-repo-check", "--json", "--enable", "--disable",
    "--output-schema", "--model", "--image", "--ephemeral", "-c, --config",
)
missing = [f for f in required_flags if f not in help_exec]
assert not missing, f"codex exec missing flags: {missing}"

subprocess.check_call(["codex", "exec", "resume", "--help"], stdout=subprocess.DEVNULL)

features = subprocess.check_output(["codex", "features", "list"], text=True)
needed = ("shell_tool", "unified_exec", "view_image", "multi_agent", "image_generation", "plugins", "apps")
broken = []
for name in needed:
    m = re.search(rf"^{re.escape(name)}\s+(\S+)", features, re.M)
    if not m or m.group(1) == "removed":
        broken.append((name, m.group(1) if m else "missing"))
assert not broken, f"codex features removed/missing: {broken}"
print(f"SMOKE PASS: {ver}")
PY
then
  log "FAIL 候选镜像 ${candidate} 兼容性自检未通过！拒绝切换，保留当前版本 (${current})。"
  docker rmi -f "$candidate" >/dev/null 2>&1 || true
  exit 1
fi

log "SWAP 备份旧镜像为 dfy-coder:prev 并切换新版本 ${latest}..."
docker tag dfy-coder:local dfy-coder:prev
docker tag "$candidate" dfy-coder:local
docker rmi "$candidate" >/dev/null 2>&1 || true

"${compose[@]}" up -d --no-deps coder
sleep 3
running=$(docker inspect -f '{{.State.Running}}' dfy-coder-1 2>/dev/null || echo false)
if [[ "$running" != "true" ]]; then
  log "FAIL 新版 coder 启动异常，自动回滚到 dfy-coder:prev！"
  docker tag dfy-coder:prev dfy-coder:local
  "${compose[@]}" up -d --no-deps coder
  exit 1
fi

log "DONE coder 已安全升级到 @openai/codex@${latest}（旧镜像保留在 dfy-coder:prev）。"
