"""账上的公司、用途和日汇总。模型只认调用方实际记下的名字。"""
from .. import config


COMPANIES = {
    "api.deepseek.com": "DeepSeek", "deepseek": "DeepSeek",
    "openrouter.ai": "OpenRouter", "openrouter": "OpenRouter",
    "generativelanguage.googleapis.com": "Google", "google": "Google", "gemini": "Google",
    "api.openai.com": "OpenAI", "openai": "OpenAI",
    "api.x.ai": "xAI", "xai": "xAI",
    "draw_gemini": "Google", "music_lyria": "Google", "draw_openai": "OpenAI",
    "draw_xai": "xAI", "animate_xai": "xAI",
    "codex_image": "OpenAI", "codex_sound": "OpenAI", "codex_code": "OpenAI",
}
PURPOSES = {"draw_gemini": "画画", "draw_openai": "画画", "draw_xai": "画画", "codex_image": "画画",
            "music_lyria": "音乐", "codex_sound": "声音", "animate_xai": "视频", "codex_code": "写代码"}


def company(name):
    return COMPANIES.get(name, name)


def purpose(name):
    return PURPOSES.get(name, name)


def model(name):
    return "" if name in PURPOSES else name


def normalize(usage):
    return usage | {"provider": company(usage["provider"]), "purpose": purpose(usage["purpose"]),
                    "model": model(usage["model"])}


def connect(db):
    for name, function in (("bill_company", company), ("bill_purpose", purpose), ("bill_model", model)):
        db.create_function(name, 1, function, deterministic=True)


OFFSET = config.TIMEZONE_HOURS * 3600
DAILY = f"""
    SELECT CAST((json_extract(raw, '$.at') + {OFFSET}) / 86400 AS INTEGER) * 86400 - {OFFSET} AS day,
           bill_company(json_extract(raw, '$.provider')) AS provider,
           bill_model(json_extract(raw, '$.model')) AS model,
           bill_purpose(json_extract(raw, '$.purpose')) AS purpose,
           COUNT(*) AS calls, TOTAL(json_extract(raw, '$.ok') = 0) AS failed,
           TOTAL(json_extract(raw, '$.read')) AS read, TOTAL(json_extract(raw, '$.written')) AS written,
           TOTAL(json_extract(raw, '$.cost')) AS cost
    FROM calls WHERE json_extract(raw, '$.at') <= ? GROUP BY 1, 2, 3, 4
"""
