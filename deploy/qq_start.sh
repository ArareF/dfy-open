#!/bin/bash
set -euo pipefail
: "${QQ_ACCESS_TOKEN:?缺 QQ_ACCESS_TOKEN}" "${QQ_ACCOUNT:?缺 QQ_ACCOUNT}"

umask 077
python3 - <<'PY'
import json
import os
from pathlib import Path

directory = Path('/app/data/config')
directory.mkdir(parents=True, exist_ok=True)
settings = {'networks': {
    'httpServers': [], 'httpClients': [], 'wsClients': [],
    'wsServers': [{'name': 'dfy', 'host': '0.0.0.0', 'port': 3001, 'path': '/', 'role': 'Universal',
                   'accessToken': os.environ['QQ_ACCESS_TOKEN'], 'messageFormat': 'array', 'reportSelfMessage': False}],
}, 'statusCommand': {'enabled': False}}
for name, value in [('onebot.json', settings),
                    (f"onebot_{os.environ['QQ_ACCOUNT']}.json", settings | {'mode': 'snapshot'})]:
    file = directory / name
    file.write_text(json.dumps(value, ensure_ascii=False) + '\n', encoding='utf-8')
    os.chown(file, int(os.environ['SNOWLUMA_UID']), int(os.environ['SNOWLUMA_GID']))
PY

setpriv --reuid="$SNOWLUMA_UID" --regid="$SNOWLUMA_GID" --clear-groups python3 /opt/dfy/qq_window.py &
window=$!
/root/start.sh &
desktop=$!
trap 'kill "$window" "$desktop" 2>/dev/null || true' EXIT
trap 'exit 0' TERM INT
wait -n "$window" "$desktop"
