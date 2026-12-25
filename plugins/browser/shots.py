"""她看到的画面：眼前这一屏的截图，画上鼠标在哪，或者放大其中一块。

位置一律写成占这一屏的几分之几（0～1），不跟着窗口大小走。
放大是给瞄准用的：拿真网页考过她的模型，二三十像素的东西看整屏报位置常常偏几十像素，放大三倍再报都落在五像素以内。
在图上叠带编号的格子试过，反而更不准。
"""

from io import BytesIO

from PIL import Image, ImageDraw

ZOOM = 3
QUALITY = 80
RING = 14  # 圈多大：中间空着，不挡住点到的东西
WHOLE = (0.0, 0.0, 1.0, 1.0)

Spot = tuple[float, float]
Area = tuple[float, float, float, float]  # 左、上、宽、高


def around(at: Spot) -> Area:
    """以 at 为中心的那一块，贴着边的往里收。"""
    side = 1 / ZOOM
    left, top = (min(max(0.0, v - side / 2), 1 - side) for v in at)
    return left, top, side, side


def picture(png: bytes, mouse: Spot | None = None, area: Area = WHOLE) -> bytes:
    """截图（PNG）变成给她看的 JPEG。"""
    img = Image.open(BytesIO(png)).convert("RGB")
    if mouse is not None:
        x, y = mouse[0] * img.width, mouse[1] * img.height
        draw = ImageDraw.Draw(img)
        for grow, color in ((1, "white"), (0, "red")):  # 白边衬着，红底上也看得见
            draw.ellipse((x - RING - grow, y - RING - grow, x + RING + grow, y + RING + grow),
                         outline=color, width=2 + 2 * grow)
    if area != WHOLE:
        left, top, w, h = area
        box = (left * img.width, top * img.height, (left + w) * img.width, (top + h) * img.height)
        img = img.resize(img.size, Image.Resampling.LANCZOS, box=box)
    out = BytesIO()
    img.save(out, "JPEG", quality=QUALITY)
    return out.getvalue()
