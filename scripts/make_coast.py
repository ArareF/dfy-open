"""Natural Earth 10m land → studio/theme/coast.svg（公有领域）。投影常量与 studio/site.py 的 ATLAS_* 一致。"""
import json
import math
import sys

SRC, OUT = sys.argv[1], sys.argv[2]
LNG0, LNG1, LAT0, LAT1 = 113.0, 146.0, 21.0, 46.0
K = math.cos(math.radians(34)) * 100  # 经度 1° 的单位数
U = 100                               # 纬度 1° 的单位数
TOL = 0.35                            # 简化容差（单位），≈ 350 米
W, H = (LNG1 - LNG0) * K, (LAT1 - LAT0) * U


def proj(lng, lat):
    return ((lng - LNG0) * K, (LAT1 - lat) * U)


def clip(poly):
    """Sutherland–Hodgman 裁到 [0,W]×[0,H]。"""
    for inside, inter in (
        (lambda p: p[0] >= 0, lambda a, b: (0, a[1] + (b[1] - a[1]) * (0 - a[0]) / (b[0] - a[0]))),
        (lambda p: p[0] <= W, lambda a, b: (W, a[1] + (b[1] - a[1]) * (W - a[0]) / (b[0] - a[0]))),
        (lambda p: p[1] >= 0, lambda a, b: (a[0] + (b[0] - a[0]) * (0 - a[1]) / (b[1] - a[1]), 0)),
        (lambda p: p[1] <= H, lambda a, b: (a[0] + (b[0] - a[0]) * (H - a[1]) / (b[1] - a[1]), H)),
    ):
        out = []
        for i, cur in enumerate(poly):
            prev = poly[i - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(inter(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(inter(prev, cur))
        poly = out
        if not poly:
            return []
    return poly


def dp(pts, tol):
    if len(pts) < 3:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1
        n = math.hypot(dx, dy) or 1e-9
        best, idx = 0, -1
        for i in range(a + 1, b):
            d = abs(dy * (pts[i][0] - x1) - dx * (pts[i][1] - y1)) / n
            if d > best:
                best, idx = d, i
        if best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(pts, keep) if k]


def area(p):
    return abs(sum(p[i - 1][0] * p[i][1] - p[i][0] * p[i - 1][1] for i in range(len(p)))) / 2


rings = []
for f in json.load(open(SRC, encoding="utf-8"))["features"]:
    g = f["geometry"]
    polys = g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]
    for poly in polys:
        outer = poly[0]
        lngs = [c[0] for c in outer]
        lats = [c[1] for c in outer]
        if max(lngs) < LNG0 or min(lngs) > LNG1 or max(lats) < LAT0 or min(lats) > LAT1:
            continue
        for ring in poly:
            p = clip([proj(*c[:2]) for c in ring])
            if len(p) < 3:
                continue
            m = len(p) // 2  # 闭合环首尾重合，拆成两半各自简化
            p = dp(p[:m + 1], TOL) + dp(p[m:] + [p[0]], TOL)[1:-1]
            if len(p) >= 3 and area(p) > 0.8:  # 比 ~0.01 平方度还小的小岛不画
                rings.append(p)

d = "".join("M" + " ".join(f"{x:.1f} {y:.1f}" for x, y in r) + "Z" for r in rings)
svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W:.0f} {H:.0f}">'
       f'<!-- Natural Earth 1:10m land（公有领域），{LNG0}–{LNG1}°E，{LAT0}–{LAT1}°N，'
       f'x = (经度 - {LNG0}) × cos34° × 100，y = ({LAT1} - 纬度) × 100 -->'
       f'<path id="land" d="{d}"/></svg>\n')
open(OUT, "w", encoding="utf-8", newline="\n").write(svg)
print(len(rings), "rings", len(svg) // 1024, "KB", f"{W:.0f}x{H:.0f}")
