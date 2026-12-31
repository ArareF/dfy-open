"""棋盘的图和原样的文字。"""
from PIL import Image, ImageDraw, ImageFont

PIXELS, MARGIN = 720, 44
PIECE = .39  # 棋子半径占一格多少
COLORS = ("", "黑", "白")
PAINT = {"wood": "#f6dba6", "wood_line": "#b07a45", "wood_axis": "#4a2f1d",
         "blue": "#a9cff2", "blue_line": "#5f8fb8", "blue_axis": "#4a2f1d",
         "black": "#4a2f1d", "white": "#fffdf7", "accent": "#f08a4b"}


def words(game):
    status = f"轮到{COLORS[game['turn']]}子。" if game["turn"] else (
        f"{COLORS[game['winner']]}子赢了。" if game["winner"] else "和棋了。")
    lines = [game["name"] + "。" + status]
    if game["paired"]:
        lines.append(f"我执{COLORS[game['mine']]}子。")
    if game["note"]:
        lines.append(game["note"])
    for color in (1, 2):
        places = [f"第{r + 1}行第{c + 1}列" for r, line in enumerate(game["board"])
                  for c, piece in enumerate(line) if piece == color]
        lines.append(f"{COLORS[color]}子：" + ("、".join(places) if places else "还没有") + "。")
    return "\n".join(lines)


def picture(game, rule, path):
    size, margin, colors = PIXELS, MARGIN, PAINT
    image = Image.new("RGB", (size, size), colors[rule.SURFACE])
    draw, font = ImageDraw.Draw(image), ImageFont.load_default(size=18)
    step = (size - margin * 2) / rule.SIZE
    for n in range(rule.SIZE):
        p = margin + (n + .5) * step
        draw.text((p, margin / 2), str(n + 1), anchor="mm", font=font, fill=colors[rule.SURFACE + "_axis"])
        draw.text((margin / 2, p), str(n + 1), anchor="mm", font=font, fill=colors[rule.SURFACE + "_axis"])
    inset = .5 if rule.PLACEMENT == "intersections" else 0
    first, last = margin + inset * step, size - margin - inset * step
    for n in range(rule.SIZE + (not inset)):
        p = margin + (n + inset) * step
        draw.line((first, p, last, p), fill=colors[rule.SURFACE + "_line"])
        draw.line((p, first, p, last), fill=colors[rule.SURFACE + "_line"])
    for r, c in rule.STARS:
        x, y = margin + (c + .5) * step, margin + (r + .5) * step
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=colors[rule.SURFACE + "_line"])
    radius = step * PIECE
    for r, line in enumerate(game["board"]):
        for c, piece in enumerate(line):
            if piece:
                x, y = margin + (c + .5) * step, margin + (r + .5) * step
                draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                             fill=colors["black" if piece == 1 else "white"], outline=colors["black"])
    image.save(path, "WEBP", quality=90)
