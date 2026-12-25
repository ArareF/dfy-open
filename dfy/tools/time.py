"""生活日：过了零点还没睡不算第二天，生活时区里过了 DAY_STARTS 才算新的一天。日记、约定、翻某一天都按它。
"""

from datetime import date, datetime, time, timedelta

from .. import config


def life_day(t: datetime) -> date:
    """t 算在哪个生活日：生活时区里过了 DAY_STARTS 才算新的一天（熬夜过了零点写的日记还是前一天的）。"""
    return (t.astimezone(config.LIFE_TZ) - config.DAY_STARTS).date()


def day_span(day: date) -> tuple[datetime, datetime]:
    """生活日 day 从几点到几点：[day 的 DAY_STARTS, 第二天的 DAY_STARTS)。life_day(t) == day 就是 t 落在这里面。"""
    start = datetime.combine(day, time(), tzinfo=config.LIFE_TZ) + config.DAY_STARTS
    return start, start + timedelta(days=1)


def life_moment(day: date, at: time) -> datetime:
    """生活日 day 里的 at 这个钟点：DAY_STARTS 之前的钟点落在第二天的日历上。"""
    early = timedelta(hours=at.hour, minutes=at.minute) < config.DAY_STARTS
    return datetime.combine(day + timedelta(days=1 if early else 0), at, tzinfo=config.LIFE_TZ)
