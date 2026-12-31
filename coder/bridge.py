"""Codex 的唯一编程工具：MCP 标准输入输出转到已有沙盒接口。"""
import asyncio
import json
import os
import sys

import httpx

from dfy import config

TOOL = {"name": "work", "description": "在沙盒里动手；路径都是沙盒相对路径。",
        "inputSchema": {"type": "object", "properties": {
            "operation": {"type": "string", "enum": ["list", "read", "write", "command", "draft", "start", "stop", "log", "browser_mouse"]},
            "args": {"type": "object", "description":
                "list/read: path；write: path,text；command: path,argv；draft: name；"
                "start: name,argv,path,at,every；stop/log: name；browser_mouse: url,text。"}},
            "required": ["operation", "args"], "additionalProperties": False}}


async def dispatch(post, operation, args):
    if operation in ("list", "read", "write", "command"):
        return await post("/code", {"operation": operation, "args": args})
    if operation == "draft":
        return await post("/tools/draft", args)
    if operation in ("start", "stop", "log"):
        return await post("/programs/" + operation, args)
    if operation == "browser_mouse":
        return await post("exit:/creative/browser_mouse", args)
    raise ValueError("没有这个做法。")


async def main():
    async with httpx.AsyncClient(timeout=config.CREATIVE_API_SECONDS) as http:
        async def post(path, body):
            prefix = "EXIT" if path.startswith("exit:") else "SANDBOX"
            response = await http.post(os.environ[prefix + "_URL"] + path.removeprefix("exit:"), json=body,
                                       headers={"Authorization": "Bearer " + os.environ[prefix + "_TOKEN"]})
            response.raise_for_status()
            return response.json()
        while line := await asyncio.to_thread(sys.stdin.readline):
            message = json.loads(line)
            if "id" not in message:
                continue
            method = message["method"]
            if method == "initialize":
                got = {"protocolVersion": message["params"]["protocolVersion"], "capabilities": {"tools": {}},
                       "serverInfo": {"name": "sandbox", "version": "1.0"}}
            elif method == "tools/list":
                got = {"tools": [TOOL]}
            elif method == "tools/call":
                args = message["params"]["arguments"]
                try:
                    value = await dispatch(post, args["operation"], args["args"])
                    text = json.dumps(value, ensure_ascii=False)
                    if args["operation"] in ("read", "command", "log", "browser_mouse"):  # 沙盒里的原文、她登录着的网页，要交给外面的模型看
                        checked = await post("exit:/creative/check", {"text": text})
                        text = text if checked["state"] == "done" else checked["text"]
                    got = {"content": [{"type": "text", "text": text}]}
                except (httpx.HTTPError, ValueError, KeyError) as error:
                    got = {"isError": True, "content": [{"type": "text", "text": type(error).__name__}]}
            elif method == "ping":
                got = {}
            else:
                print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": {"code": -32601, "message": "没有这个做法"}}), flush=True)
                continue
            print(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": got}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
