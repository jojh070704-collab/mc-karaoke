"""노래방 앱 아이콘(assets/karaoke.ico)과 미리보기 png를 만든다.

실행: python tools/make_icon.py
"""

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT_ICO = ROOT / "assets" / "karaoke.ico"
OUT_PNG = ROOT / "assets" / "karaoke_icon_preview.png"
S = 1024  # 크게 그려서 줄이면 가장자리가 부드럽다


def lerp(a, b, t):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def draw_icon() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # 배경: 보라 → 분홍 세로 그라데이션, 둥근 사각형
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    top, bottom = (108, 92, 231), (232, 67, 147)
    for y in range(S):
        gd.line([(0, y), (S, y)], fill=lerp(top, bottom, y / (S - 1)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=220, fill=255)
    img.paste(grad, (0, 0), mask)

    d = ImageDraw.Draw(img)
    white = (255, 255, 255, 255)

    # 마이크 머리(캡슐)와 격자
    cx = 420
    d.rounded_rectangle([cx - 130, 170, cx + 130, 600], radius=130, fill=white)
    for y in (300, 360, 420):
        d.line([(cx - 95, y), (cx + 95, y)], fill=(150, 110, 220, 255), width=18)

    # 받침(U자 고리), 기둥, 바닥
    d.arc([cx - 215, 330, cx + 215, 760], start=0, end=180, fill=white, width=48)
    d.rectangle([cx - 26, 740, cx + 26, 860], fill=white)
    d.rounded_rectangle([cx - 150, 840, cx + 150, 896], radius=28, fill=white)

    # 음표(8분음표)
    nx, ny = 760, 690
    d.ellipse([nx - 95, ny - 68, nx + 75, ny + 68], fill=white)
    d.rectangle([nx + 40, 250, nx + 78, ny], fill=white)
    d.polygon([(nx + 78, 250), (nx + 210, 330), (nx + 210, 420), (nx + 78, 345)], fill=white)
    return img


def main() -> None:
    OUT_ICO.parent.mkdir(parents=True, exist_ok=True)
    big = draw_icon()
    icon = big.resize((256, 256), Image.LANCZOS)
    icon.save(OUT_ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    preview = Image.new("RGBA", (256 + 64 + 48 + 32 + 16 + 5 * 16, 256 + 32), (240, 240, 240, 255))
    x = 16
    for size in (256, 64, 48, 32, 16):
        preview.alpha_composite(big.resize((size, size), Image.LANCZOS), (x, 16))
        x += size + 16
    preview.save(OUT_PNG)
    print("만듦:", OUT_ICO, OUT_PNG)


if __name__ == "__main__":
    main()
