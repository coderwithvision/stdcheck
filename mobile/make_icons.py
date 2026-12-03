"""Puts StdCheck's icon into the generated Android project (replaces Capacitor's default launcher icons)."""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "static", "icons", "icon-512.png")
RES = os.path.join(os.path.dirname(HERE), "android", "app", "src", "main", "res")
SIZES = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def main():
    if not os.path.isdir(RES):
        print("no android project yet; nothing to do")
        return
    try:
        from PIL import Image
    except ImportError:
        print("Pillow not installed: keeping the default icon")
        return
    im = Image.open(SRC).convert("RGBA")
    for d, px in SIZES.items():
        out = os.path.join(RES, f"mipmap-{d}")
        if not os.path.isdir(out):
            continue
        r = im.resize((px, px), Image.LANCZOS)
        for name in ("ic_launcher.png", "ic_launcher_round.png", "ic_launcher_foreground.png"):
            r.save(os.path.join(out, name))
    # the adaptive-icon XML would draw the default foreground over ours: remove it
    for d in ("mipmap-anydpi-v26",):
        p = os.path.join(RES, d)
        if os.path.isdir(p):
            for f in os.listdir(p):
                os.remove(os.path.join(p, f))
    print("icons replaced")


if __name__ == "__main__":
    sys.exit(main())
