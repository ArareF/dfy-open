"""想做的东西、画画：拿原件修改，或把原件变成几秒的动图。"""
from sandbox.runtime import result
from sandbox.tools.shared import run


async def act(client, call):
    args, action = call["args"], call["action"]
    catalog = await client.post("/creative", {"self": args.get("self", False)})
    refs = client.refs(call) + catalog["refs"]
    if args.get("self") and not catalog["refs"]:
        return result("还没有我的参考图。", "question")
    if any(not ref["mime"].startswith("image/") for ref in refs):
        return result("选的那个不是图。", "question")
    if action in ("edit", "animate") and not refs:
        return result("要改的是哪张图？", "question")
    params = {"prompt": args["prompt"], "refs": refs, "size": args.get("size", catalog["size"]),
              "ratio": args.get("ratio", catalog["ratio"])}
    kind = "draw"
    if action == "animate":
        if len(refs) != 1:
            return result("这次让哪一张动起来？", "question")
        kind = "animate"
        params["seconds"] = int(args.get("seconds", catalog["video_seconds"]))
        if not 0 < params["seconds"] <= catalog["video_max"]:
            return result("动图设得太长了，做不了这么长。", "question")
    return await client.make(call, kind, params, catalog)


if __name__ == "__main__":
    run(act)
