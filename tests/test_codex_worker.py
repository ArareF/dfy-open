"""Codex 工作进程与网关的离线单测：错误提取与脱敏、凭证安全写回、网关时限对齐。"""
import ast
import importlib.util
import json
import os
from pathlib import Path

from dfy import config

ROOT = Path(__file__).resolve().parent.parent


def _load(rel: str, name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_codex_gate_timeout_covers_draw_deadline():
    tree = ast.parse((ROOT / "deploy/codex_gate.py").read_text(encoding="utf-8"))
    val = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "TUNNEL_TIMEOUT" for t in node.targets)
    )
    assert val > config.DRAW_DEADLINE_SECONDS


def test_codex_worker_extracts_and_scrubs_failure_reason():
    w = _load("deploy/codex_worker.py", "codex_worker_test")
    opaque = "rt_opaque_token_998877665544"
    auth_blob = json.dumps({"tokens": {"refresh_token": opaque, "access_token": "acc_1234567890"}}).encode()
    secrets = w.extract_secrets(auth_blob)
    assert opaque in secrets

    events = w.parse_events(
        b'not json\n'
        b'{"type": "error", "message": "401 Unauthorized Bearer secret_abc123.xyz"}\n'
        + f'{{"type": "turn.failed", "error": {{"message": "refresh failed token={opaque} sk-abcdef1234567890"}}}}\n'.encode()
    )
    detail = w.failure_detail(1, events, b"", secrets=secrets)
    assert "rc=1" in detail
    assert "refresh failed" in detail
    assert opaque not in detail
    assert "sk-abcdef1234567890" not in detail
    assert "[REDACTED]" in detail

    jwt = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.signature_value_xyz"
    detail2 = w.failure_detail(2, [], f"line1\nFailed: {jwt}\n".encode())
    assert "rc=2" in detail2 and "Failed:" in detail2
    assert jwt not in detail2 and "[REDACTED]" in detail2


def test_codex_worker_syncs_refreshed_auth_safely(tmp_path, monkeypatch):
    w = _load("deploy/codex_worker.py", "codex_worker_sync_test")
    auth_dir = tmp_path / "auth"
    auth_dir.mkdir()
    auth_file = auth_dir / "auth.json"
    old = json.dumps({"tokens": {"access_token": "old_12345678"}}).encode()
    auth_file.write_bytes(old)
    home = tmp_path / "home"
    home.mkdir()

    before = w._prepare_auth(home, auth_file=auth_file)
    assert before == old
    assert not (home / "auth.json").is_symlink()
    # 未变不写回
    synced, _ = w._sync_auth(home, before, auth_file=auth_file)
    assert not synced
    # 损坏 JSON 不写回
    (home / "auth.json").write_bytes(b"{broken")
    synced, _ = w._sync_auth(home, before, auth_file=auth_file)
    assert not synced and auth_file.read_bytes() == old
    # 任务期间外部重登改写了 auth_file：放弃写回，绝不覆盖新登录
    relogged = json.dumps({"tokens": {"access_token": "relogged_999999"}}).encode()
    auth_file.write_bytes(relogged)
    new = json.dumps({"tokens": {"access_token": "new_12345678"}}).encode()
    (home / "auth.json").write_bytes(new)
    synced, after = w._sync_auth(home, before, auth_file=auth_file)
    assert not synced and after == new and auth_file.read_bytes() == relogged
    # 正常情况原子写回
    before2 = w._prepare_auth(home, auth_file=auth_file)
    (home / "auth.json").write_bytes(new)
    synced, _ = w._sync_auth(home, before2, auth_file=auth_file)
    assert synced and auth_file.read_bytes() == new
    # 只读/写盘异常不向外冒泡，不丢任务结果
    before3 = w._prepare_auth(home, auth_file=auth_file)
    (home / "auth.json").write_bytes(old)
    monkeypatch.setattr(os, "open", lambda *a, **kw: (_ for _ in ()).throw(PermissionError("ro")))
    synced, after3 = w._sync_auth(home, before3, auth_file=auth_file)
    assert not synced and after3 == old
