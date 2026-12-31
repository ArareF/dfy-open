"""写代码、做完了吗、作品：继续上次、回答问题、拿回程序和截图。"""
import base64
import json

from sandbox.runtime import inside, result
from sandbox.tools.shared import file_id, run


async def act(client, call):
    args = call["args"]
    catalog = await client.post("/creative", {})
    if not catalog["providers"]["code"]:
        return result("写代码还没接上，暂时用不了。", "failed")
    state = client.root / "workspace/coding.json"
    sessions = json.loads(state.read_text(encoding="utf-8")) if state.exists() else {}
    project = args.get("project", file_id(call["id"]))
    previous = sessions.get(project, {"thread": "", "tool": ""})
    refs = client.refs(call)
    params = {"prompt": args["prompt"], "project": project, "thread": previous["thread"],
              "tool": args.get("tool", previous["tool"]), "sources": [r["path"] for r in refs],
              "refs": [r for r in refs if r["mime"].startswith("image/")]}
    got = await client.post("/paid", {"id": call["id"] + ":codex_code", "provider": "codex_code", "params": params})
    if got["state"] == "uncertain":
        got = {"state": "done", "data": await client.post("/creative/result", {"id": call["id"] + ":codex_code"})}
    if got["state"] != "done":
        return got
    got = got["data"]
    if "thread" in got:
        sessions[project] = {"thread": got["thread"], "tool": params["tool"]}
        state.write_text(json.dumps(sessions), encoding="utf-8")
    images = []
    if "screenshot" in got:
        path = inside(client.root / "raw", file_id(call["id"]) + ".webp")
        path.write_bytes(base64.b64decode(got["screenshot"], validate=True))
        images.append(path.relative_to(client.root).as_posix())
    return result(got["text"], got["state"], images=images, files=got.get("files", []),
                  cursor=json.dumps({"project": project}, ensure_ascii=False))


if __name__ == "__main__":
    run(act)
