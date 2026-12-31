"""音乐和声音：每次新写一首，不把参考曲当成可续改的原件。"""
from sandbox.runtime import result
from sandbox.tools.shared import run


async def act(client, call):
    args = call["args"]
    catalog = await client.post("/creative", {})
    params = {"prompt": args["prompt"], "lyrics": args.get("lyrics", ""), "refs": client.refs(call),
              "seconds": float(args.get("seconds", catalog["sound_seconds"])),
              "instrumental": call["action"] == "compose"}
    if not 0 < params["seconds"] <= catalog["sound_max"]:
        return result("这段设得太长了，做不了这么长。", "question")
    if any(not ref["mime"].startswith("image/") for ref in params["refs"]):
        return result("曲子不能接着改，只能重新写一首。", "failed")
    return await client.make(call, "music" if call["action"] == "compose" else "sound", params, catalog)


if __name__ == "__main__":
    run(act)
