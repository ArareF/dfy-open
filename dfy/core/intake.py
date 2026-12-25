"""选择本轮交给模型的刺激和图片。这里只读取快照，是否已交付由主循环记事件。"""

from ..kernel.stimuli import Level, Stimulus
from ..session import SessionView

_FACE_KINDS = frozenset({"said", "scene"})


def select(ready: list[Stimulus], *, face_to_face: bool) -> list[Stimulus]:
    """附带项跟随主项。当面说话优先于后台消息，同时带上积压的画面。"""
    along = [x for x in ready if x.level == Level.ALONG]
    rest = [x for x in ready if x.level != Level.ALONG]
    first = min(rest, key=lambda x: (-x.level, x.id), default=None)
    main = [first] if first is not None else []
    if face_to_face and first is not None:
        face = [x for x in rest if x.kind in _FACE_KINDS]
        if first.kind in _FACE_KINDS or any(x.kind == "said" for x in face):
            main = face
    return sorted(along + main, key=lambda x: (x.at, x.id))


def images(out: list[Stimulus], session: SessionView | None) -> list[dict]:
    """当面只取最后一份带图的刺激，排除上次给过的同目录同名图片。其他来源保持原序。"""
    latest = next((x for x in reversed(out) if x.kind in _FACE_KINDS and x.images), None)
    seen = set()
    if latest is not None and session is not None:
        previous = next((m["images"] for m in reversed(session.messages) if m.get("images")), ())
        seen = {(p.get("dir", ""), p.get("file", "")) for p in previous}
    pics = []
    for x in out:
        if x.kind not in _FACE_KINDS:
            pics.extend(x.images)
        elif x is latest:
            pics.extend(p for p in x.images if (p.get("dir", ""), p.get("file", "")) not in seen)
    return pics
