"""监视器：只读账和每分钟的样子，按选中的日期合好时间轴和图表。"""
import json
import sqlite3
from collections import defaultdict

from .. import config
from ..received import clock as hour, local
from .feed import midnight
from . import billing

TABLES = ("calls", "call_days", "monitor", "")
MISSING = "没有记录"
DAY = 86400
BUCKET = 600


def timeline(frames, start, end):
    spans = []

    def add(a, b, doing, stamina=None, end_stamina=None):
        if b <= a:
            return
        if spans and spans[-1]["doing"] == doing:
            spans[-1]["end"] = b
            spans[-1]["stamina_end"] = end_stamina
        else:
            spans.append({"start": a, "end": b, "doing": doing,
                          "stamina_start": stamina, "stamina_end": end_stamina})

    add(start, frames[0]["at"] if frames else end, MISSING)
    for index, frame in enumerate(frames):
        following = frames[index + 1] if index + 1 < len(frames) else frame
        until = following["at"] if index + 1 < len(frames) else end
        known = min(until, frame["at"] + config.MONITOR_STALE_SECONDS)
        last = following if known == until else frame
        add(frame["at"], known, frame["kind"], frame.get("levels", {}).get("stamina"), last.get("levels", {}).get("stamina"))
        add(known, until, MISSING)
    return spans


def charts(frames, start):
    buckets, previous = {}, {"him": 0, "her": 0}
    previous_at = start
    for frame in frames:
        at = start + int((frame["at"] - start) // BUCKET) * BUCKET
        row = buckets.setdefault(at, {"at": at, "level_at": frame["at"], "messages": None, "levels": frame["levels"]})
        if "messages" in frame:
            # 停记期间的消息不知道具体时间，不能堆到恢复那一分钟。
            if frame["at"] - previous_at <= config.MONITOR_STALE_SECONDS:
                if row["messages"] is None:
                    row["messages"] = {"him": 0, "her": 0}
                for who in previous:
                    row["messages"][who] += frame["messages"][who] - previous[who]
            previous = frame["messages"]
            previous_at = frame["at"]
    return list(buckets.values())


class Reader:
    def __init__(self, path):
        self.db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        billing.connect(self.db)
        self.db.set_authorizer(lambda action, table, *_: sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_READ
                               and table not in TABLES else sqlite3.SQLITE_OK)

    def bill(self, now, selected=None):
        groups = {k: defaultdict(float) for k in ("days", "providers", "purposes")}
        latest, details = {}, []
        rows = self.db.execute("""
            SELECT day, provider, model, purpose, SUM(calls), SUM(failed), SUM(read), SUM(written), SUM(cost)
            FROM (""" + billing.DAILY + """ UNION ALL SELECT * FROM call_days WHERE day <= ?)
            GROUP BY 1, 2, 3, 4 ORDER BY day DESC, SUM(cost) DESC
        """, (now, now))
        for at, provider, model, purpose, calls, failed, read, written, cost in rows:
            for group, name in (("days", f"{local(at):%Y-%m-%d}"), ("providers", provider), ("purposes", purpose)):
                groups[group][name] += cost
            if at == selected:
                details.append({"provider": provider, "model": model, "purpose": purpose, "calls": calls,
                                "failed": failed, "read": read, "written": written, "cost": round(cost, 6)})
        for model, provider, purpose, ok in self.db.execute("""
            SELECT bill_model(json_extract(raw, '$.model')), bill_company(json_extract(raw, '$.provider')),
                   bill_purpose(json_extract(raw, '$.purpose')), json_extract(raw, '$.ok') FROM calls
            WHERE rowid IN (SELECT MAX(rowid) FROM calls WHERE json_extract(raw, '$.at') BETWEEN ? AND ?
                            GROUP BY bill_company(json_extract(raw, '$.provider')), bill_model(json_extract(raw, '$.model')),
                                     CASE WHEN bill_model(json_extract(raw, '$.model')) = ''
                                          THEN bill_purpose(json_extract(raw, '$.purpose')) ELSE '' END)
        """, (now - config.MONITOR_MODEL_FAIL_SECONDS, now)):
            latest[model or f"{provider} · {purpose}"] = ok
        rows = {k: [{"name": name, "cost": round(cost, 6)} for name, cost in v.items()] for k, v in groups.items()}
        return rows | {"today": groups["days"][f"{local(now):%Y-%m-%d}"], "total": sum(groups["days"].values()),
                       "failing": [model for model, ok in latest.items() if not ok], "details": details}

    def earliest(self, now):
        at = self.db.execute("SELECT MIN(at) FROM monitor WHERE at <= ?", (now,)).fetchone()[0]
        return midnight(now if at is None else at)

    def snapshot(self, now, selected=None):
        today = midnight(now)
        start = today if selected is None else selected
        earliest = self.earliest(now)
        week = today - ((today - start) // (7 * DAY)) * 7 * DAY
        first = max(earliest, week - 6 * DAY)
        by_day = defaultdict(list)
        # 一周的图不需要任务、提醒和余额，更不需要聊天原文。
        rows = self.db.execute("""
            SELECT at, json_extract(raw, '$.kind'), json_extract(raw, '$.levels'), json_extract(raw, '$.messages')
            FROM monitor WHERE at BETWEEN ? AND ? ORDER BY at
        """, (first, min(week + DAY, now)))
        for at, kind, levels, messages in rows:
            frame = {"at": at, "kind": kind, "levels": json.loads(levels)}
            if messages is not None:
                frame["messages"] = json.loads(messages)
            by_day[midnight(at)].append(frame)
        row = self.db.execute("SELECT at, raw FROM monitor WHERE at <= ? ORDER BY at DESC LIMIT 1", (now,)).fetchone()
        state = json.loads(row[1]) | {"at": row[0]} if row else {}
        bill = self.bill(now, start)
        stale = not state or now - state["at"] > config.MONITOR_STALE_SECONDS
        issues = ["她停住了，没有新的记录。"] if stale else [] if state["online"] else ["她暂时连不上。"]
        if state:
            issues += state["asks"] + [f"{hour(at)} {what}" for at, what in state["troubles"]]
        issues += [f"{model} 刚才没叫通。" for model in bill["failing"]]
        days = []
        for offset in range(7):
            at = week - offset * DAY
            if at < earliest:
                break
            spans = timeline(by_day[at], at, min(at + DAY, now))
            # 细条每十分钟一个色块，避免把一周逐分钟记录发给浏览器。
            thin = []
            for span in spans:
                if thin and int((thin[-1]["start"] - at) // BUCKET) == int((span["start"] - at) // BUCKET):
                    thin[-1]["end"] = span["end"]
                else:
                    thin.append({k: span[k] for k in ("start", "end", "doing")})
            days.append({"start": at, "timeline": thin})
        hourly = defaultdict(dict)
        for at, provider, cost in self.db.execute("""
            SELECT CAST((json_extract(raw, '$.at') - ?) / 3600 AS INTEGER) * 3600 + ?,
                   bill_company(json_extract(raw, '$.provider')), TOTAL(json_extract(raw, '$.cost'))
            FROM calls WHERE json_extract(raw, '$.at') >= ? AND json_extract(raw, '$.at') < ?
              AND json_extract(raw, '$.at') <= ? GROUP BY 1, 2
        """, (start, start, start, start + DAY, now)):
            hourly[at][provider] = round(cost, 6)
        previous = self.db.execute("SELECT raw FROM monitor WHERE at BETWEEN ? AND ? ORDER BY at DESC LIMIT 1",
                                   (now - 3600 - config.MONITOR_STALE_SECONDS, now - 3600)).fetchone()
        delta = {key: round(state["levels"][key] - json.loads(previous[0])["levels"][key]) for key in state["levels"]} \
            if previous else None
        return {"now": now, "timezone": config.TIMEZONE_HOURS, "state": state, "stale": stale, "issues": issues,
                "days": days, "today": today, "earliest": earliest, "selected": start, "delta": delta,
                "charts": charts(by_day[start], start),
                "messages": by_day[start][-1].get("messages") if by_day[start] else None,
                "timeline": timeline(by_day[start], start, min(start + DAY, now)),
                "hourly": [{"at": at, "providers": values} for at, values in sorted(hourly.items())], "bill": bill,
                "stale_seconds": config.MONITOR_STALE_SECONDS}

    def close(self):
        self.db.close()
