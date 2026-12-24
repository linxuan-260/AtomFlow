# -*- coding: utf-8 -*-
"""生成 AtomFlow应用图标（氧化铪晶格 / 原子结构 / 蓝色科技风）。

输出：
  desktop/assets/app.png   256x256
  desktop/assets/app.ico   16/24/32/48/64/128/256 多尺寸
依赖：Pillow
"""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(HERE, 'assets')
S = 512          # 超采样画布
OUT = 256


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def rounded_mask(size, radius):
    m = Image.new('L', (size, size), 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def main():
    os.makedirs(ASSETS, exist_ok=True)
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    px = img.load()

    # ---- 深蓝渐变底 + 中心径向光 ----
    top = (5, 17, 36)
    bot = (10, 40, 82)
    cx = cy = S / 2.0
    for y in range(S):
        t = y / (S - 1)
        base = lerp(top, bot, t)
        for x in range(S):
            r = math.hypot(x - cx, y - cy) / (S * 0.62)
            glow = max(0.0, 1.0 - r) ** 2 * 0.55
            col = lerp(base, (40, 130, 215), glow)
            px[x, y] = (col[0], col[1], col[2], 255)

    d = ImageDraw.Draw(img, 'RGBA')

    # ---- 蜂窝晶格背景（低透明度青色线） ----
    hex_r = 46
    dx = hex_r * 1.732
    dy = hex_r * 1.5
    lat = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    dl = ImageDraw.Draw(lat)
    for row in range(-1, 9):
        for col in range(-1, 8):
            hx = col * dx + (dx / 2 if row % 2 else 0)
            hy = row * dy
            pts = []
            for k in range(6):
                a = math.radians(60 * k + 30)
                pts.append((hx + hex_r * math.cos(a), hy + hex_r * math.sin(a)))
            dl.polygon(pts, outline=(70, 170, 240, 46), width=3)
    img.alpha_composite(lat)

    # ---- 内部 IC 晶圆环 ----
    d.ellipse([62, 62, S - 62, S - 62], outline=(56, 189, 248, 70), width=4)
    d.ellipse([86, 86, S - 86, S - 86], outline=(56, 189, 248, 32), width=2)

    # ---- 氧化铪晶格：中心 Hf + 6 个 O 原子（八面体/立方配位透视） ----
    c = (S / 2, S / 2)
    r_o = 138
    o_pos = []
    for k in range(6):
        ang = math.radians(-90 + 60 * k)
        squash = 0.86 if k % 2 == 0 else 1.0
        o_pos.append((c[0] + r_o * squash * math.cos(ang), c[1] + r_o * 0.72 * math.sin(ang) if k % 2 == 0 else c[1] + r_o * 0.80 * math.sin(ang)))
    # 修正：规则八面体投影（上下 + 四个侧向）
    o_pos = [
        (c[0], 108), (c[0] + 150, 196), (c[0] + 150, 316),
        (c[0], 404), (c[0] - 150, 316), (c[0] - 150, 196),
    ]

    # 发光层（模糊后叠加）
    glow = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    dg = ImageDraw.Draw(glow)
    for p in o_pos:
        dg.line([c, p], fill=(56, 189, 248, 190), width=14)
    dg.line([o_pos[0], o_pos[1], o_pos[2], o_pos[3], o_pos[4], o_pos[5], o_pos[0]], fill=(56, 189, 248, 90), width=8)
    dg.ellipse([c[0] - 96, c[1] - 96, c[0] + 96, c[1] + 96], fill=(56, 189, 248, 200))
    for p in o_pos:
        dg.ellipse([p[0] - 46, p[1] - 46, p[0] + 46, p[1] + 46], fill=(125, 211, 252, 190))
    glow = glow.filter(ImageFilter.GaussianBlur(26))
    img.alpha_composite(glow)

    # 键（清晰层）
    bonds = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    db = ImageDraw.Draw(bonds)
    for p in o_pos:
        db.line([c, p], fill=(186, 230, 253, 235), width=8)
    db.line([o_pos[0], o_pos[1], o_pos[2], o_pos[3], o_pos[4], o_pos[5], o_pos[0]], fill=(125, 211, 252, 150), width=5)
    img.alpha_composite(bonds)

    def sphere(canvas, pos, radius, cols, hi=True):
        x, y = pos
        layer = Image.new('RGBA', (S, S), (0, 0, 0, 0))
        dd = ImageDraw.Draw(layer)
        steps = max(8, int(radius))
        for i in range(steps, 0, -1):
            t = 1.0 - i / steps
            col = lerp(cols[0], cols[1], t)
            r = radius * i / steps
            dd.ellipse([x - r, y - r, x + r, y + r], fill=(col[0], col[1], col[2], 255))
        if hi:
            hr = radius * 0.30
            dd.ellipse([x - radius * 0.38 - hr, y - radius * 0.42 - hr, x - radius * 0.38 + hr, y - radius * 0.42 + hr],
                       fill=(255, 255, 255, 185))
        # 描边高光
        dd.ellipse([x - radius, y - radius, x + radius, y + radius], outline=(219, 240, 255, 160), width=3)
        canvas.alpha_composite(layer)

    # O 原子（外层小、青蓝）
    for p in o_pos:
        sphere(img, p, 34, [(186, 232, 255), (14, 116, 184)])
    # 中心 Hf 原子（大、亮蓝）
    sphere(img, c, 76, [(224, 244, 255), (2, 96, 168)])

    # 中心 "Hf" 标签（白色，小尺寸下仍可辨认中心原子）
    try:
        from PIL import ImageFont
        font = None
        for fp in (r'C:\Windows\Fonts\segoeuib.ttf', r'C:\Windows\Fonts\arialbd.ttf', r'C:\Windows\Fonts\segoeui.ttf'):
            if os.path.exists(fp):
                font = ImageFont.truetype(fp, 62)
                break
        if font:
            d2 = ImageDraw.Draw(img)
            tx, ty = c[0], c[1] - 2
            txt = 'Hf'
            bb = d2.textbbox((0, 0), txt, font=font)
            w, h = bb[2] - bb[0], bb[3] - bb[1]
            d2.text((tx - w / 2 - bb[0], ty - h / 2 - bb[1]), txt, font=font, fill=(255, 255, 255, 245))
    except Exception:
        pass

    # ---- 四角科技风括角 ----
    inset, ln, w = 30, 74, 11
    d3 = ImageDraw.Draw(img)
    colb = (56, 189, 248, 235)
    for (ax, ay, sx, sy) in ((inset, inset, 1, 1), (S - inset, inset, -1, 1),
                             (inset, S - inset, 1, -1), (S - inset, S - inset, -1, -1)):
        d3.line([(ax, ay + sy * ln), (ax, ay), (ax + sx * ln, ay)], fill=colb, width=w, joint='curve')

    # ---- 圆角裁切 + 外描边 ----
    mask = rounded_mask(S, 92)
    out = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    od = ImageDraw.Draw(out)
    od.rounded_rectangle([3, 3, S - 4, S - 4], radius=90, outline=(96, 190, 255, 170), width=6)

    png = out.resize((OUT, OUT), Image.LANCZOS)
    png_path = os.path.join(ASSETS, 'app.png')
    png.save(png_path)
    ico_path = os.path.join(ASSETS, 'app.ico')
    png.save(ico_path, format='ICO', sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print('icon written:', png_path, ico_path)


if __name__ == '__main__':
    main()
