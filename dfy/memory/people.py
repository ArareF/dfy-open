"""认人：认聊天软件给的号码，不认名字。一个人一页，一页能挂几个号码。对应「认识的人」。"""
from unicodedata import category, normalize


def visible(name):
    """去掉昵称里夹带的看不见的控制字符。"""
    return "".join(c for c in name if category(c) != "Cf")


def key(name):
    """全角半角、大小写、空格不同，算同一个写法。"""
    return "".join(normalize("NFKC", visible(name)).lower().split())


def safe(name):
    """名字要当文件名用。"""
    return visible(name).strip().replace("/", "／").replace("\\", "＼")[:60]


def latest(names):
    return sorted(names, key=names.get, reverse=True)


class People:
    def __init__(self, store, soul, him, his):
        """his：他在各家的号码，比如 qq:123。"""
        self.store, self.db, self.soul, self.him, self.his = store, store.db, soul, him, set(his)
        # who 是号码，或者没有号码的名字（name:小明）；page 是他那一页叫什么
        self.db.execute("CREATE TABLE IF NOT EXISTS memory_people (who TEXT PRIMARY KEY, page TEXT)")

    def _claims(self):
        return {number: self.him for number in self.his} | dict(self.db.execute("SELECT who, page FROM memory_people").fetchall())

    def _claim(self, who, page):
        self.db.execute("INSERT OR REPLACE INTO memory_people VALUES (?, ?)", (who, page))

    def _numbers(self):
        """号码 → {用过的名字: 最近哪时候用的}。别人改成他的名字，不算那个人的名字。"""
        return {number: {n: at for n, at in names.items() if number in self.his or key(n) != key(self.him)}
                for number, names in self.store.names().items()}

    def page(self, name, since=0):
        """她写的一个名字是哪一页的人。只写了前半截的，从 since 起说过话的人里只对得上一个才算。"""
        claims, numbers = self._claims(), self._numbers()
        if page := claims.get(f"name:{key(name)}"):
            return page
        if key(name) == key(self.him):
            return self.him
        same = {n for n, names in numbers.items() if key(name) in map(key, names)}
        pages = {key(p): p for p in self.soul.people()}
        if not same and key(name) not in pages and len(key(name)) > 1:
            same = {n for n, names in numbers.items() if any(at >= since and key(x).startswith(key(name)) for x, at in names.items())}
        homes = {claims.get(n) or safe(latest(numbers[n])[0]) if numbers[n] else n for n in same}
        if len(same) == 1 or len(homes) == 1 and same <= claims.keys():
            return homes.pop()
        return pages.get(key(name)) or safe(name)

    def pages(self, names, since=0):
        return list(dict.fromkeys(self.page(n, since) for n in names if key(n) and key(n) != "我"))

    def settle(self):
        """改了名的换成现在的名字，同一个号码的几页并成一页。"""
        claims, numbers, pages = self._claims(), self._numbers(), list(self.soul.people())
        owners = {}
        for number, names in numbers.items():
            for name in map(key, names):
                owners.setdefault(name, set()).add(number)
        for page in pages:
            found = owners.get(key(page), set())
            if len(found) == 1 and not claims.get(*found):
                claims[next(iter(found))] = page
        for page in dict.fromkeys(claims.values()):
            mine = [n for n, p in claims.items() if p == page]
            names = {}
            for number in mine:
                for name, at in numbers.get(number, {}).items():
                    names[name] = max(at, names.get(name, 0))
            alias = {n.removeprefix("name:") for n in mine}
            old = [p for p in pages if p == page or key(p) in alias or owners.get(key(p), set()) & set(mine)
                   and owners[key(p)] <= set(mine)]
            into = self.him if page == self.him or not names else safe(latest(names)[0])
            if into in pages and into not in old:
                into = page  # 新名字跟别人的页撞了，还叫原来的
            if page == self.him or not names:
                into = page
            if old:
                self.soul.merge(old, into, [] if into == self.him else [n for n in latest(names) if safe(n) != into][:5])
                pages = [p for p in pages if p not in old] + [into]
            for who in mine:
                if who not in self.his:
                    self._claim(who, into)

    def same(self, names, by):
        """有人说这几个名字是一个人。他说的直接算，别人说的要这几个人自己都认。"""
        said, pages = self.pages(by), self.pages(names)
        if len(pages) < 2 or self.him not in said and not set(pages) <= set(said):
            return
        claims, numbers = self._claims(), self._numbers()
        into = self.him if self.him in pages else next((p for p in pages if p in claims.values()), pages[0])
        for number, seen in numbers.items():
            if number not in self.his and (claims.get(number) or seen and safe(latest(seen)[0])) in pages:
                self._claim(number, into)
        for who, page in claims.items():
            if page in pages and who not in self.his:
                self._claim(who, into)
        for name in names:
            if not any(key(name) in map(key, seen) for seen in numbers.values()):
                self._claim(f"name:{key(name)}", into)
        self.soul.merge([p for p in pages if p in self.soul.people()], into, [n for n in map(safe, names) if n != into])
