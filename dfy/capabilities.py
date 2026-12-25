"""一次启动实际接上的能力。沿用 boot 顶层字段，清单只含开关、服务名和顺序，不含凭据。"""

from dataclasses import asdict, dataclass, field, fields

from . import config, events as ev

VERSION = 1
NEW_FIELDS = {"capabilities_version", "decision", "jev", "night_check", "media_async", "chat_apps"}


@dataclass(frozen=True)
class Capabilities:
    plugins: list[str]
    chat_apps: list[str]
    decision: bool
    jev: bool
    night_check: bool
    media_async: bool
    pet: bool = False
    writes: bool = False
    draw: bool = False
    painters: list[str] = field(default_factory=list)
    compose: bool = False
    sound: bool = False
    instrumental: bool = False
    animate: bool = False
    listen: bool = False
    voice: bool = False
    claude_look: bool = False
    helper: str = ""
    read_plan: bool = False
    assist: str = ""
    capabilities_version: int = VERSION

    def record(self) -> dict:
        """原来的可选项仍然只记接上的，新开关显式区分没接和老档案没记录。"""
        return {k: v for k, v in asdict(self).items() if v or k == "plugins" or k in NEW_FIELDS}

    @classmethod
    def from_boot(cls, boot: dict, segment: list[ev.Event]) -> "Capabilities":
        version = boot.get("capabilities_version", 0)
        if version not in (0, VERSION):
            raise ValueError(f"不支持的启动能力清单版本 {version}")
        data = {f.name: boot[f.name] for f in fields(cls) if f.name in boot}
        if version == 0:
            # 旧档只记用过的判断、校对，画画等在主循环里同步完成。
            data.update(capabilities_version=0, jev=True, media_async=False, chat_apps=list(config.CHAT_APP_NAMES),
                        decision=any(e.kind == ev.MODEL_IO and e.payload["provider"] == "google"
                                     and e.payload["role"] == "perceive" for e in segment),
                        night_check=any(e.kind == ev.NIGHT_CHECK for e in segment))
            if "assist" not in data and data.get("helper") in config.ASSIST_PROVIDERS:
                data["assist"] = data["helper"]
            if data.get("draw") and "painters" not in data:
                data["painters"] = ["GPT"]
        return cls(**data)
