"""画一张可以继续改的 SVG 图，不依赖第三方库。"""

from pathlib import Path

WIDTH = 640
HEIGHT = 400
BACKGROUND = "#e8f3f7"
WATER = "#8db7ca"
SUN = "#f4cf82"
OUTPUT = Path("picture.svg")


def main() -> None:
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
  <rect width="{WIDTH}" height="{HEIGHT}" fill="{BACKGROUND}"/>
  <circle cx="460" cy="115" r="48" fill="{SUN}"/>
  <path d="M0 270 Q160 220 320 270 T640 270 V400 H0 Z" fill="{WATER}"/>
</svg>
'''
    OUTPUT.write_text(svg, encoding="utf-8")
    print(f"画好了：{OUTPUT}")


if __name__ == "__main__":
    main()
