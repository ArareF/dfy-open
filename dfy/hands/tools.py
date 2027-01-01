"""手自带的工具：记事本、查旧事、问做到哪了、取消、插队、看一眼、算数、翻作品、问她。"""
import ast
import asyncio
import operator
from datetime import datetime

from .. import config
from ..received import ZONE, local
from .work import Outcome, Tool

STATES = {"queued": "排着", "running": "在做", "uncertain": "说不准成没成"}
SIGNS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
         ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.USub: operator.neg}


def calculate(node):
    """只认数和加减乘除。"""
    match node:
        case ast.Expression():
            return calculate(node.body)
        case ast.Constant(value=int() | float()):
            return node.value
        case ast.UnaryOp():
            return SIGNS[type(node.op)](calculate(node.operand))
        case ast.BinOp():
            return SIGNS[type(node.op)](calculate(node.left), calculate(node.right))
    raise SyntaxError


class Builtins:
    def __init__(self, ledger, clock, queue, recall, due):
        """recall(想找什么) 交回旧事；due(记的事) 到点了。"""
        self.ledger, self.clock, self.queue, self.recall, self.due = ledger, clock, queue, recall, due
        self.changed = asyncio.Event()

    def tools(self):
        return [
            Tool("note", "记下一件事。写了时间的，到点会提醒。",
                 {"what": "记什么", "when": "几点提醒，写成 2026-01-02 08:30，不用提醒就不写"}, self.note, ("what",)),
            Tool("notes", "看记事本。", {}, self.notes, awaited=True),
            Tool("cross", "划掉记事本里的一条。", {"note": "那一条的编号"}, self.cross, ("note",)),
            Tool("recall", "想以前的事。", {"what": "想找什么"}, self.old, ("what",), awaited=True),
            Tool("progress", "看清单做到哪儿了。", {}, self.progress, awaited=True),
            Tool("cancel", "停下清单里的一件。", {"job": "那件的编号"}, self.cancel, ("job",)),
            Tool("hurry", "把排着的一件挪到最前。", {"job": "那件的编号"}, self.hurry, ("job",)),
            Tool("look", "说不准成没成的，去看一眼。", {"job": "那件的编号"}, self.look, ("job",)),
            Tool("calculate", "算数。", {"what": "算式，只有数和加减乘除"}, self.calc, ("what",), awaited=True),
            Tool("works", "翻以前的作品，看编号。", {}, self.works),
            Tool("ask", "拿不准，问她。", {"question": "问她的话"}, self.ask, ("question",)),
        ]

    async def note(self, call, args):
        try:
            due = datetime.strptime(args["when"], "%Y-%m-%d %H:%M").replace(tzinfo=ZONE).timestamp() if args.get("when") else 0
        except ValueError:
            return Outcome("没记下：时间要写成 2026-01-02 08:30。", seen=True)
        self.ledger.put("note", {"id": call.id, "text": args["what"], "due": due, "told": False})
        self.changed.set()
        return Outcome(f"记在本子上了：{args['what']}", note=f"编号 {call.id}")

    async def notes(self, call, args):
        notes = self.ledger.open("note")
        lines = [(n["id"], n["text"] + (f"（{local(n['due']):%m月%d日 %H:%M}）" if n["due"] else "")) for n in notes]
        return Outcome("记事本上记着：\n" + "\n".join(text for _, text in lines) if lines else "记事本现在空着。",
                       note="\n".join(f"{id} {text}" for id, text in lines))

    async def cross(self, call, args):
        note = self.ledger.get("note", args["note"])
        self.ledger.put("note", note, open=False)
        return Outcome(f"把「{note['text']}」划掉了。")

    async def reminders(self):
        """一直等着，到点就提醒。"""
        while True:
            self.changed.clear()
            coming = sorted((n for n in self.ledger.open("note") if n["due"] and not n["told"]), key=lambda n: n["due"])
            if not coming:
                await self.changed.wait()
            elif coming[0]["due"] <= self.clock.now():
                self.ledger.put("note", coming[0] | {"told": True})
                await self.due("\n".join(filter(None, (coming[0]["text"], coming[0].get("inside")))))  # inside：到日子才打开的
            else:
                await self.clock.wait(self.changed, coming[0]["due"])

    async def old(self, call, args):
        return Outcome(await self.recall(args["what"]) or f"关于「{args['what']}」，想不起来了。")

    async def progress(self, call, args):
        jobs = [j for j in self.queue.jobs.values() if j["id"] != call.id]
        return Outcome("\n".join(f"{j['want']}：{STATES[j['state']]}" for j in jobs) or "手头没有别的事。",
                       note="\n".join(f"{j['id']} {j['want']}" for j in jobs))

    async def cancel(self, call, args):
        job = self.queue.jobs[args["job"]]
        return Outcome(f"「{job['want']}」{await self.queue.cancel(job)}")

    async def hurry(self, call, args):
        job = self.queue.jobs[args["job"]]
        self.queue.hurry(job)
        return Outcome(f"把「{job['want']}」挪到最前面了。")

    async def look(self, call, args):
        return Outcome(await self.queue.execute(self.queue.jobs[args["job"]]), seen=True)

    async def calc(self, call, args):
        try:
            return Outcome(f"{args['what']} = {calculate(ast.parse(args['what'], mode='eval')):g}")
        except (SyntaxError, KeyError, ArithmeticError):
            return Outcome(f"「{args['what']}」算不出来。", "failed")

    async def works(self, call, args):
        lines = [f"{w['id']} {local(w['at']):%Y年%m月%d日} {w['wanted']}｜{w['description']}"
                 for w in self.ledger.recent("work", config.HAND_WORKS)]
        return Outcome("翻了翻以前的作品。", seen=True, note="\n".join(lines) or "还没有作品。")

    async def ask(self, call, args):
        return Outcome(args["question"], "question")
