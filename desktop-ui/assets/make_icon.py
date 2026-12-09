"""程序图标：同一份 SHAPES 生成 app.ico 和 logo.svg。用法：python make_icon.py 输出目录。

踩坑：logo.svg 只用 fill 属性不写 style（页面 CSP）；16 像素下仍要能认出。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, OSError):
    pass

SIZE = 1024
INK, YELLOW = "#17191c", "#ffd91a"
SHAPES = [
    ("rect", (32, 32, 992, 992, 220), INK),
    ("rect", (170, 230, 854, 700, 197), YELLOW),
    ("polygon", [(260, 660), (420, 660), (230, 820)], YELLOW),
    ("circle", (342, 465, 62), INK),
    ("circle", (512, 465, 62), INK),
    ("circle", (682, 465, 62), INK),
]
ICO_SIZES = [(s, s) for s in (16, 20, 24, 32, 40, 48, 64, 128, 256)]


def draw() -> Image.Image:
    image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    canvas = ImageDraw.Draw(image)
    for kind, args, color in SHAPES:
        if kind == "rect":
            x0, y0, x1, y1, radius = args
            canvas.rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=color)
        elif kind == "polygon":
            canvas.polygon(args, fill=color)
        else:
            cx, cy, r = args
            canvas.ellipse((cx - r, cy - r, cx + r, cy + r), fill=color)
    return image


def svg() -> str:
    parts = []
    for kind, args, color in SHAPES:
        if kind == "rect":
            x0, y0, x1, y1, radius = args
            parts.append(f'<rect x="{x0}" y="{y0}" width="{x1 - x0}" height="{y1 - y0}" rx="{radius}" fill="{color}"/>')
        elif kind == "polygon":
            points = "".join(f"{'M' if i == 0 else 'L'}{x} {y}" for i, (x, y) in enumerate(args))
            parts.append(f'<path d="{points}Z" fill="{color}"/>')
        else:
            cx, cy, r = args
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{color}"/>')
    return f'<svg class="logo" viewBox="0 0 {SIZE} {SIZE}" aria-hidden="true">{"".join(parts)}</svg>\n'


def main() -> int:
    if len(sys.argv) != 2:
        print("用法：python make_icon.py 输出目录", file=sys.stderr)
        return 2
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    draw().save(out / "app.ico", sizes=ICO_SIZES)
    (out / "logo.svg").write_bytes(svg().encode("utf-8"))
    print(f"已生成 {out / 'app.ico'} 和 {out / 'logo.svg'}（logo.svg 的内容整段贴进 index.html 的品牌区）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
