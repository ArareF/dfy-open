"""热记忆：灵魂文件夹里的 Markdown，人也能读能改。对应「人格」「说话方式」「长期记忆」「认识的人」「日记」。

长期记忆和每个人的页里，一件事一行：- 2026-12-28｜一般｜内容 <!--冷记忆的编号-->
人物介绍一条一行：- 认识｜内容；旧的整段介绍按句读入。
"""
import re

LINE = re.compile(r"^- (\S+?)｜(随手|一般|很深)｜(.*?)(?: <!--(\d+)-->)?$", re.M)
ALIASES = 5  # 页头最多记几个别的名字


class Soul:
    def __init__(self, folder):
        self.folder = folder
        self.pending = None
        for name in ("认识的人", "日记"):
            (folder / name).mkdir(parents=True, exist_ok=True)

    def read(self, name):
        if self.pending is not None and name in self.pending:
            return self.pending[name] or ""
        path = self.folder / f"{name}.md"
        return path.read_text(encoding="utf-8").strip() if path.exists() else ""

    def write(self, name, text):
        """text 是 None 就把这一页去掉。"""
        path = self.folder / f"{name}.md"
        if not path.resolve().is_relative_to(self.folder.resolve()):
            raise ValueError("记忆页不在灵魂文件夹里")
        if self.pending is not None:
            self.pending[name] = text and text.strip()
            return
        if text is None:
            path.unlink(missing_ok=True)
            return
        path.with_suffix(".tmp").write_text(text.strip() + "\n", encoding="utf-8", newline="\n")
        path.with_suffix(".tmp").replace(path)

    def pages(self):
        """长期记忆，和每个人的页。"""
        people = {f"认识的人/{p.stem}" for p in (self.folder / "认识的人").glob("*.md")}
        if self.pending is not None:
            people.update(p for p in self.pending if p.startswith("认识的人/"))
            people -= {p for p, text in self.pending.items() if text is None}
        return ["长期记忆", *sorted(people)]

    def entries(self):
        """热着的每一件：（在哪页, 整行, 哪天, 多深, 内容, 编号）。手写的没有编号，是 0。"""
        return [(page, m[0], m[1], m[2], m[3], int(m[4] or 0)) for page in self.pages() for m in LINE.finditer(self.read(page))]

    def add(self, people, day, depth, text, id):
        """跟谁有关就写到谁的页上，跟谁都无关的写进长期记忆。"""
        for page in [f"认识的人/{name}" for name in people] or ["长期记忆"]:
            old = self.read(page) or f"# {page.split('/')[-1]}"
            if f"<!--{id}-->" not in old:
                self.write(page, f"{old}\n- {day}｜{depth}｜{' '.join(text.split())} <!--{id}-->")

    def replace(self, id, text=None):
        """换掉一件的内容，不给内容就去掉。"""
        for page, line, day, depth, _, found in self.entries():
            if found == id:
                new = f"- {day}｜{depth}｜{' '.join(text.split())} <!--{id}-->\n" if text else ""
                self.write(page, (self.read(page) + "\n").replace(line + "\n", new))

    def facts(self, name):
        """旧介绍按句拆开，经历仍由冷记忆编号管理。"""
        text = LINE.sub("", self.read(f"认识的人/{name}"))
        facts = []
        for line in text.splitlines():
            if line.startswith("- 认识｜"):
                facts.append(line.removeprefix("- 认识｜"))
            elif line.strip() and not line.startswith("#"):
                facts.extend(s.strip().removeprefix("- ") for s in re.split(r"(?<=[。！？!?])", line) if s.strip())
        return facts

    def people(self):
        return {page.split("/", 1)[1]: self.facts(page.split("/", 1)[1]) for page in self.pages()[1:]}

    def know(self, name, changes):
        """只改点到的认识，空原句是新增，空新句是删除。原句引错了就当新增。"""
        page = f"认识的人/{name}"
        facts = self.facts(name)
        for change in changes:
            old, new = change.get("old", ""), " ".join(change.get("new", "").split())
            if old in facts:
                n = facts.index(old)
                facts[n:n + 1] = [new] if new else []
            elif new and new not in facts:
                facts.append(new)
        self._page(name, self.also(name), facts, [m[0] for m in LINE.finditer(self.read(page))])

    def _page(self, name, also, facts, lines):
        head = f"# {name}" + (f"（也叫{'、'.join(also)}）" if also else "")
        self.write(f"认识的人/{name}", "\n".join([head, *(f"- 认识｜{fact}" for fact in facts), "", *lines]))

    def also(self, name):
        """这一页上记着的别的名字。"""
        found = re.match(r"# .*（也叫(.*)）$", self.read(f"认识的人/{name}").partition("\n")[0])
        return found[1].split("、") if found else []

    def merge(self, names, into, also):
        """几页并成一页，换成 into 这个名字，原来的名字记在页头。"""
        also = [n for n in dict.fromkeys([*also, *names, *(a for n in names for a in self.also(n))]) if n != into][:ALIASES]
        if names == [into] and also == self.also(into):
            return
        facts = list(dict.fromkeys(f for n in names for f in self.facts(n)))
        lines = {m[4] or m[0]: m[0] for n in names for m in LINE.finditer(self.read(f"认识的人/{n}"))}
        for name in names:
            self.write(f"认识的人/{name}", None)
        self._page(into, also, facts, sorted(lines.values(), key=lambda line: line.split("｜")[0]))

    def edit(self, name, old, new):
        """改一句。没有原句就是往后加。"""
        text = self.read(name)
        if not old and new not in text:
            self.write(name, f"{text}\n{new}")
        elif old and old in text:
            self.write(name, text.replace(old, new, 1))

    def opening(self, days):
        """她的灵魂，原文拼在一起。"""
        diaries = sorted(p.stem for p in (self.folder / "日记").glob("*.md"))[-days:]
        texts = [self.read(n) for n in ("人格", "说话方式")]
        texts += [LINE.sub(r"- \1 \3", self.read(page)).replace("- 认识｜", "- ") for page in self.pages()]
        texts += [self.read(f"日记/{day}") for day in diaries]
        return "\n\n".join(filter(None, texts))
