"""Procedural animated scene engine (make_scene / make_quick_scene)."""
import ast
import json
import math
import random
import re
import subprocess
from .core import safe, tool
from .deps import MissingDependency, need
from .media import _audio_secs, _cut_background
from .music import _music_tail

def _col(c, default=(128, 128, 128)):
    try:
        from PIL import ImageColor
        if isinstance(c, (list, tuple)): return tuple(int(v) for v in c[:3])
        return ImageColor.getrgb(str(c))[:3]
    except Exception: return default


def _cmix(a, b, u): return tuple(int(a[i] + (b[i] - a[i]) * u) for i in range(3))


def _cycle(colors, ph):
    n = len(colors); x = (ph % 1.0) * n; i = int(x) % n
    return _cmix(colors[i], colors[(i + 1) % n], x - int(x))


def _pingpong(t, period): return 0.5 - 0.5 * math.cos(2 * math.pi * t / max(period, 0.1))


def _f(d, k, default):
    try: return float(d.get(k, default))
    except Exception: return float(default)


_LAYER_TYPES = ("solid", "gradient", "image", "clouds", "stars", "rain", "snow", "waves", "hills", "sun", "moon", "ground")


def _layer_render(L, t, W, H, dur, cache):
    from PIL import Image, ImageDraw, ImageFilter, ImageOps
    ty = str(L.get("type", "")).lower(); key = id(L)
    if ty == "solid":
        return Image.new("RGBA", (W, H), _col(L.get("color", "#000000")) + (255,))
    if ty == "gradient":
        cols = [_col(c) for c in (L.get("colors") or ["#87ceeb", "#e0f7fa"])]
        if len(cols) < 2: cols = cols * 2
        if str(L.get("motion", "")).lower() == "colorcycle":
            ph = t / max(_f(L, "period", max(dur, 1)), 0.1); top = _cycle(cols, ph); bot = _cycle(cols[1:] + cols[:1], ph)
        else: top, bot = cols[0], cols[1]
        if ("g", key) not in cache: cache[("g", key)] = Image.linear_gradient("L").resize((W, H))
        return ImageOps.colorize(cache[("g", key)], black=top, white=bot).convert("RGBA")
    if ty == "image":
        src = L.get("src") or L.get("path")
        if not src: raise ValueError("an image layer needs 'src'")
        ck = ("i", src)
        if ck not in cache:
            im = Image.open(safe(src)).convert("RGBA"); sc = max(W / im.width, H / im.height)
            cache[ck] = im.resize((max(int(im.width * sc + 0.999), W), max(int(im.height * sc + 0.999), H)), Image.LANCZOS)
        im = cache[ck]; w0, h0 = im.size; mo = str(L.get("motion", "static")).lower(); per = _f(L, "period", 4)
        if mo == "scroll":
            sp = _f(L, "speed", 0.1); dx = _f(L, "dx", -sp); dy = _f(L, "dy", 0)
            tk = ("t", src, dy != 0)
            if tk not in cache:
                tile = Image.new("RGBA", (w0 * 2, h0 * (2 if dy else 1)))
                tile.paste(im, (0, 0)); tile.paste(ImageOps.mirror(im), (w0, 0))
                if dy: tile.paste(ImageOps.flip(im), (0, h0)); tile.paste(ImageOps.flip(ImageOps.mirror(im)), (w0, h0))
                cache[tk] = tile
            tile = cache[tk]; tw, th = tile.size
            ox = int((-dx * W * t) % tw); oy = int((-dy * H * t) % th) if dy else 0
            out = Image.new("RGBA", (W, H))
            for px_ in (-ox, tw - ox):
                for py_ in ((-oy, th - oy) if dy else ((H - h0) // 2,)): out.paste(tile, (px_, py_))
            return out
        u = _pingpong(t, per); z = 1.0; cx = cy = 0.5
        if mo == "pan": z = 1 + _f(L, "zoom", 0.2); cx = u
        elif mo == "zoom": z = 1 + _f(L, "zoom", 0.25) * u
        elif mo == "bob": z = 1.1; cy = u
        elif mo == "sway": z = 1.1; cx = u
        ww, wh = W / z, H / z; x0 = cx * (w0 - ww); y0 = cy * (h0 - wh)
        return im.resize((W, H), Image.BILINEAR, box=(x0, y0, x0 + ww, y0 + wh))
    rng = random.Random(int(_f(L, "seed", 7))); lay = Image.new("RGBA", (W, H), (0, 0, 0, 0)); d = ImageDraw.Draw(lay)
    if ty == "clouds":
        n = int(_f(L, "count", 5)); sp = _f(L, "speed", 0.03); y0, y1 = _f(L, "y_min", 0.05), _f(L, "y_max", 0.35)
        col = _col(L.get("color", "#ffffff")) + (int(_f(L, "alpha", 220)),)
        for i in range(n):
            x0 = rng.random(); y = rng.uniform(y0, y1) * H; sz = rng.uniform(0.08, 0.18) * W; mult = rng.uniform(0.6, 1.4)
            cw = sz * 2.2; x = ((x0 * (W + 2 * cw) + sp * W * mult * t) % (W + 2 * cw)) - cw
            for dx_, dy_, r_ in ((0, 0, 0.5), (0.45, 0.1, 0.38), (-0.45, 0.12, 0.34), (0.15, -0.18, 0.4)):
                d.ellipse([x + dx_ * sz - r_ * sz, y + dy_ * sz - r_ * sz * 0.7, x + dx_ * sz + r_ * sz, y + dy_ * sz + r_ * sz * 0.7], fill=col)
        return lay.filter(ImageFilter.GaussianBlur(max(W // 200, 1)))
    if ty == "stars":
        for i in range(int(_f(L, "count", 60))):
            x, y = rng.random() * W, rng.random() * H * _f(L, "height", 0.7); ph = rng.random(); r = rng.uniform(0.8, 2.2) * max(W / 640, 1)
            a = int(255 * (0.35 + 0.65 * (0.5 + 0.5 * math.sin(2 * math.pi * (t * 0.5 + ph)))))
            d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, a))
        return lay
    if ty in ("rain", "snow"):
        rain = ty == "rain"; vy = _f(L, "speed", 1.2 if rain else 0.25)
        for i in range(int(_f(L, "count", 120 if rain else 80))):
            x0, y0 = rng.random(), rng.random(); y = ((y0 + vy * t * rng.uniform(0.8, 1.2)) % 1) * H
            if rain: x = x0 * W; d.line([(x, y), (x - 3, y + H * 0.04)], fill=(200, 220, 255, 170), width=max(W // 400, 1))
            else:
                x = x0 * W + 10 * math.sin(2 * math.pi * (t * 0.3 + y0)); r = rng.uniform(1.5, 3.2) * max(W / 640, 1)
                d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 230))
        return lay
    if ty in ("waves", "hills"):
        hills = ty == "hills"; base = _f(L, "y", 0.7) * H; amp = _f(L, "amp", 0.03) * H; fr = _f(L, "freq", 1.2 if hills else 2)
        sp = _f(L, "speed", 0.15); ph = _f(L, "phase", 0)
        pts = [(x, base + amp * math.sin(2 * math.pi * (fr * x / W + sp * t + ph)) +
                (0.4 * amp * math.sin(2 * math.pi * (2.3 * fr * x / W + sp * t * 0.6 + 2 * ph)) if hills else 0)) for x in range(0, W + 8, 8)]
        d.polygon(pts + [(W, H), (0, H)], fill=_col(L.get("color", "#2e7d32" if hills else "#1e90ff")) + (int(_f(L, "alpha", 255)),))
        return lay
    if ty in ("sun", "moon"):
        x, y, r = _f(L, "x", 0.8), _f(L, "y", 0.2), _f(L, "r", 0.07) * H
        if L.get("arc"):
            f = min(t / max(dur, 0.1), 1.0); x = 0.1 + 0.8 * f; y = 0.75 - 0.55 * math.sin(math.pi * f)
        cx, cy = x * W, y * H; col = _col(L.get("color", "#ffd54a" if ty == "sun" else "#f5f5dc"))
        for k in range(5, 0, -1):
            rr = r * (1 + 0.3 * k * (1 + 0.08 * math.sin(2 * math.pi * t / 2)))
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=col + (22,))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=col + (255,))
        return lay.filter(ImageFilter.GaussianBlur(1.2))
    if ty == "ground":
        y = _f(L, "y", 0.78) * H; d.rectangle([0, y, W, H], fill=_col(L.get("color", "#c2a878")) + (255,))
        sp = _f(L, "scroll", 0); step = W * 0.12; off = (-sp * W * t) % step; lc = _col(L.get("line", "#a08850")) + (255,)
        if sp:
            for i in range(-1, int(W / step) + 3):
                xx = i * step + off; d.line([(xx, y + H * 0.02), (xx - W * 0.03, H)], fill=lc, width=max(W // 320, 2))
        else: d.line([(0, y), (W, y)], fill=lc, width=max(W // 320, 2))
        return lay
    raise ValueError(f"unknown layer type '{ty}'. Use one of: " + ", ".join(_LAYER_TYPES))


_ACTIONS = ("idle", "walk", "run", "wave", "jump", "dance", "talk", "bow")

_MOODS = {"happy": dict(smile=0.95, brow=0.3), "sad": dict(smile=-0.7, brow=-0.6), "surprised": dict(smile=0.0, brow=1.0, mouth=0.8),
          "angry": dict(smile=-0.4, brow=-1.0), "neutral": dict(smile=0.0)}


def _pose(action, tt):
    s, c, pi = math.sin, math.cos, math.pi
    P = dict(tl=0.0, tr=0.0, kl=0.0, kr=0.0, al=0.1, ar=-0.1, bl=0.2, br=0.2, lean=0.0, tilt=0.0, bob=0.0, sway=0.0, smile=0.4, brow=0.0, mouth=0.0)
    if action == "idle":
        b = s(2 * pi * 0.5 * tt); P.update(bob=0.004 * b, al=0.1 + 0.03 * b, ar=-0.1 - 0.03 * b, tilt=0.03 * s(pi * 0.5 * tt))
    elif action in ("walk", "run"):
        run = action == "run"; p = 2 * pi * (2.6 if run else 1.5) * tt; A = 0.95 if run else 0.55; K = 1.3 if run else 0.8
        P.update(tl=A * s(p), tr=-A * s(p), kl=K * max(0, c(p)), kr=K * max(0, -c(p)), al=-(0.9 if run else 0.5) * s(p), ar=(0.9 if run else 0.5) * s(p),
                 bl=1.2 if run else 0.35, br=1.2 if run else 0.35, lean=0.22 if run else 0.05, bob=-(0.05 if run else 0.015) * c(p) ** 2,
                 sway=0.04 * s(p), smile=0.5 if run else 0.4)
    elif action == "wave":
        P.update(ar=2.55, br=0.3 + 0.7 * s(2 * pi * 2.6 * tt), smile=0.9, mouth=0.15, tilt=0.06 * s(2 * pi * 0.8 * tt), bob=0.004 * s(pi * tt))
    elif action == "jump":
        u = (tt % 1.2) / 1.2
        if u < 0.2 or u >= 0.8:
            k = u / 0.2 if u < 0.2 else (1 - u) / 0.2
            P.update(bob=0.07 * k, tl=0.6 * k, tr=0.6 * k, kl=1.1 * k, kr=1.1 * k, al=-0.5 * k, ar=-0.5 * k, smile=0.5)
        else:
            v = (u - 0.2) / 0.6
            P.update(bob=-0.30 * s(pi * v), tl=0.35, tr=0.35, kl=0.8, kr=0.8, al=2.7, ar=2.7, bl=0.3, br=0.3, smile=0.95, mouth=0.3)
    elif action == "dance":
        p = 2 * pi * 1.8 * tt
        P.update(al=2.2 + 0.7 * s(p), ar=2.2 - 0.7 * s(p), bl=0.5, br=0.5, tl=0.25 * s(p), tr=-0.25 * s(p), kl=0.5 * max(0, -s(p)),
                 kr=0.5 * max(0, s(p)), bob=-0.02 * abs(s(p)), tilt=0.14 * s(p), lean=0.08 * s(p), sway=0.08 * s(p), smile=0.95, mouth=0.1)
    elif action == "talk":
        P.update(ar=0.9 + 0.45 * s(2 * pi * 1.2 * tt), br=0.9, al=0.12, tilt=0.05 * s(2 * pi * 0.7 * tt), bob=0.003 * s(pi * tt), smile=0.5)
    elif action == "bow":
        P.update(lean=0.85 * s(pi * min(tt / 1.6, 1.0)), tilt=0.1, al=0.25, ar=-0.25, smile=0.7)
    else: raise ValueError(f"unknown action '{action}'. Use one of: " + ", ".join(_ACTIONS))
    return P


_RIG_COLORS = {
    "robot": dict(body="#4a90d9", accent="#f5a623", metal="#b0bec5", eye="#00e5ff", dark="#10212b"),
    "person": dict(skin="#f1c27d", shirt="#3b82f6", pants="#374151", hair="#4b2e1e", shoes="#111827"),
}


def _head_img(style, F, C, hs, R):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (hs, hs), (0, 0, 0, 0)); d = ImageDraw.Draw(img); cx = cy = hs / 2
    op = max(F["open"], 0.08); look = F["look"]; lw = max(int(R * 0.05), 2)
    if style == "robot":
        d.line([(cx, cy - R * 0.9), (cx, cy - R * 1.25)], fill=C["metal"], width=lw)
        d.ellipse([cx - R * 0.12, cy - R * 1.38, cx + R * 0.12, cy - R * 1.14], fill=C["accent"])
        d.rounded_rectangle([cx - R * 1.05, cy - R * 0.9, cx + R * 1.05, cy + R * 0.9], radius=R * 0.35, fill=C["body"], outline=C["metal"], width=lw)
        d.rounded_rectangle([cx - R * 0.82, cy - R * 0.62, cx + R * 0.82, cy + R * 0.66], radius=R * 0.22, fill=C["dark"])
        for sgn in (-1, 1):
            ex = cx + sgn * R * 0.42 + look * R * 0.1; ey = cy - R * 0.18
            d.rounded_rectangle([ex - R * 0.2, ey - R * 0.2 * op, ex + R * 0.2, ey + R * 0.2 * op], radius=R * 0.08, fill=C["eye"])
            by = ey - R * 0.38 - R * 0.14 * F["brow"]; sl = R * 0.1 * min(F["brow"], 0)
            d.line([(ex - R * 0.2, by - sl * sgn), (ex + R * 0.2, by + sl * sgn)], fill=C["eye"], width=lw)
        my = cy + R * 0.38; mw = R * (0.28 + 0.1 * abs(F["smile"]))
        if F["mouth"] > 0.1: d.rounded_rectangle([cx - mw + look * R * 0.1, my - R * 0.3 * F["mouth"], cx + mw + look * R * 0.1, my + R * 0.3 * F["mouth"]], radius=R * 0.08, fill=C["eye"])
        elif abs(F["smile"]) > 0.15:
            if F["smile"] > 0: d.arc([cx - mw, my - R * 0.2, cx + mw, my + R * 0.2], 15, 165, fill=C["eye"], width=lw)
            else: d.arc([cx - mw, my, cx + mw, my + R * 0.4], 195, 345, fill=C["eye"], width=lw)
        else: d.line([(cx - mw, my), (cx + mw, my)], fill=C["eye"], width=lw)
    else:
        d.ellipse([cx - R, cy - R, cx + R, cy + R], fill=C["skin"])
        d.pieslice([cx - R * 1.06, cy - R * 1.08, cx + R * 1.06, cy + R * 0.95], 180, 360, fill=C["hair"])
        for sgn in (-1, 1):
            ex = cx + sgn * R * 0.4 + look * R * 0.08; ey = cy - R * 0.02; rx = R * 0.2; ry = rx * op
            d.ellipse([ex - rx, ey - ry, ex + rx, ey + ry], fill="#ffffff", outline="#222222")
            if op > 0.25: pr = rx * 0.5; d.ellipse([ex - pr + look * rx * 0.4, ey - pr, ex + pr + look * rx * 0.4, ey + pr], fill="#222222")
            by = ey - R * 0.3 - R * 0.14 * F["brow"]; sl = R * 0.12 * min(F["brow"], 0)
            d.line([(ex - rx, by - sl * sgn), (ex + rx, by + sl * sgn)], fill=C["hair"], width=lw)
        d.ellipse([cx - R * 0.07 + look * R * 0.1, cy + R * 0.12, cx + R * 0.07 + look * R * 0.1, cy + R * 0.26], fill=_cmix(_col(C["skin"]), (150, 90, 60), 0.5))
        my = cy + R * 0.5; mw = R * (0.28 + 0.1 * abs(F["smile"])); mx = look * R * 0.1
        if F["mouth"] > 0.1: d.ellipse([cx - mw + mx, my - R * 0.28 * F["mouth"], cx + mw + mx, my + R * 0.28 * F["mouth"]], fill="#7a1f1f")
        elif abs(F["smile"]) > 0.15:
            if F["smile"] > 0: d.arc([cx - mw + mx, my - R * 0.25, cx + mw + mx, my + R * 0.2], 15, 165, fill="#7a1f1f", width=lw)
            else: d.arc([cx - mw + mx, my, cx + mw + mx, my + R * 0.4], 195, 345, fill="#7a1f1f", width=lw)
        else: d.line([(cx - mw + mx, my), (cx + mw + mx, my)], fill="#7a1f1f", width=lw)
    return img


def _draw_rig(style, P, F, colors, unit, facing):
    from PIL import Image, ImageDraw, ImageOps
    S = 2; side = int(2.0 * unit) * S; ox, oy = side / 2, 1.15 * unit * S
    C = dict(_RIG_COLORS[style]); C.update({k: v for k, v in (colors or {}).items() if k in C})
    img = Image.new("RGBA", (side, side), (0, 0, 0, 0)); d = ImageDraw.Draw(img)
    X = lambda p: (ox + p[0] * unit * S, oy + p[1] * unit * S)
    add = lambda p, v: (p[0] + v[0], p[1] + v[1])
    vec = lambda a, l: (l * math.sin(a), l * math.cos(a))
    def cap(a, b, w, col):
        a, b = X(a), X(b); r = w * unit * S / 2
        d.line([a, b], fill=col, width=max(int(w * unit * S), 1))
        for q in (a, b): d.ellipse([q[0] - r, q[1] - r, q[0] + r, q[1] + r], fill=col)
    def dot(p, r, col): q = X(p); rr = r * unit * S; d.ellipse([q[0] - rr, q[1] - rr, q[0] + rr, q[1] + rr], fill=col)
    robot = style == "robot"
    limb_u = C["metal"] if robot else C["shirt"]; limb_f = C["metal"] if robot else C["skin"]; leg_c = C["metal"] if robot else C["pants"]
    foot_c = C["accent"] if robot else C["shoes"]; torso_c = C["body"] if robot else C["shirt"]; joint = C["accent"] if robot else None
    lean = P["lean"]; tx, ty = math.sin(lean), -math.cos(lean); perp = (math.cos(lean), math.sin(lean))
    sh_c = (tx * 0.30, ty * 0.30); neck_b = (tx * 0.31, ty * 0.31); neck_t = (tx * 0.36, ty * 0.36)
    def leg(h, a, k):
        kn = add(h, vec(a, 0.20)); an = add(kn, vec(a - k, 0.20))
        cap(h, kn, 0.08, leg_c); cap(kn, an, 0.07, leg_c)
        if joint: dot(kn, 0.04, joint)
        cap(an, add(an, (0.065, 0.012)), 0.055, foot_c)
    def arm(s_, a, b):
        el = add(s_, vec(a, 0.16)); wr = add(el, vec(a + b, 0.15))
        cap(s_, el, 0.065, limb_u); cap(el, wr, 0.055, limb_f)
        if joint: dot(el, 0.034, joint)
        dot(wr, 0.042, C["accent"] if robot else C["skin"])
    shL = (sh_c[0] - 0.12 * perp[0], sh_c[1] - 0.12 * perp[1]); shR = (sh_c[0] + 0.12 * perp[0], sh_c[1] + 0.12 * perp[1])
    leg((-0.05, 0.0), P["tl"], P["kl"]); arm(shL, P["al"], P["bl"])
    cap((-0.05, 0.0), (0.05, 0.0), 0.15, leg_c); cap((0.0, 0.0), neck_b, 0.27, torso_c)
    if robot: dot((tx * 0.2, ty * 0.2), 0.055, C["accent"]); dot((tx * 0.2, ty * 0.2), 0.03, C["dark"])
    else: cap((-0.05, 0.02), (0.05, 0.02), 0.04, "#1f2937")
    leg((0.05, 0.0), P["tr"], P["kr"]); cap(neck_b, neck_t, 0.06, C["metal"] if robot else C["skin"])
    la = lean + P["tilt"]; hc = add(neck_t, (0.10 * math.sin(la), -0.10 * math.cos(la)))
    R = 0.10 * unit * S; hs = int(R * 3.2)
    head = _head_img(style, F, C, hs, R).rotate(-math.degrees(la), resample=Image.BICUBIC)
    q = X(hc); img.alpha_composite(head, (int(q[0] - hs / 2), int(q[1] - hs / 2)))
    arm(shR, P["ar"], P["br"])
    if facing < 0: img = ImageOps.mirror(img); ox = side - ox
    return img.resize((side // S, side // S), Image.LANCZOS), (ox / S, oy / S)


def _timeline(ch, total):
    steps = ch.get("steps") or [{"action": ch.get("action", "idle"), "dur": total}]
    x = _f(ch, "x", 0.5); t0 = 0.0; segs = []; fdir = -1 if str(ch.get("direction", "right")).lower() == "left" else 1
    for st in steps:
        a = str(st.get("action", "idle")).lower()
        if a not in _ACTIONS: raise ValueError(f"unknown action '{a}'. Use one of: " + ", ".join(_ACTIONS))
        dur = max(_f(st, "dur", 2.0), 0.1)
        if st.get("to_x") is not None: x1 = _f(st, "to_x", x)
        elif a in ("walk", "run"): x1 = x + fdir * (0.25 if a == "run" else 0.1) * dur
        else: x1 = x
        if abs(x1 - x) > 1e-4: fdir = 1 if x1 > x else -1
        segs.append(dict(t0=t0, t1=t0 + dur, a=a, x0=x, x1=x1, dir=fdir, talk=bool(st.get("talk", a == "talk")), mood=str(st.get("mood", ch.get("mood", ""))).lower()))
        x = x1; t0 += dur
    return segs, t0


def _char_at(segs, t):
    for sg in segs:
        if sg["t0"] <= t < sg["t1"]:
            u = (t - sg["t0"]) / (sg["t1"] - sg["t0"]); return sg, t - sg["t0"], sg["x0"] + (sg["x1"] - sg["x0"]) * u
    sg = dict(segs[-1]); sg.update(a="idle", talk=False); return sg, t - segs[-1]["t1"], segs[-1]["x1"]


def _draw_character(frame, ch, idx, segs, t, W, H, cache):
    from PIL import Image, ImageDraw, ImageFilter
    sg, tt, x = _char_at(segs, t); P = _pose(sg["a"], tt)
    mood = sg["mood"]
    if mood:
        if mood not in _MOODS: raise ValueError(f"unknown mood '{mood}'. Use one of: " + ", ".join(_MOODS))
        for k, v in _MOODS[mood].items(): P[k] = v
    tb = (t + idx * 0.9) % 3.4; blink = 1 - math.sin(math.pi * tb / 0.16) if tb < 0.16 else 1.0
    mouth = P["mouth"]
    if sg["talk"]: mouth = max(mouth, 0.15 + 0.55 * abs(math.sin(2 * math.pi * 3.1 * t + 0.7 * math.sin(2 * math.pi * 1.3 * t))))
    F = dict(open=blink, mouth=mouth, smile=P["smile"], brow=P["brow"], look=0.5)
    gy = _f(ch, "y", 0.8) * H; fig_h = _f(ch, "scale", 0.45) * H; facing = sg["dir"]; cx = x * W
    sw = fig_h * 0.4; sh = max(fig_h * 0.05, 3); lift = max(-P["bob"], 0)
    lay = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    ImageDraw.Draw(lay).ellipse([cx - sw * (1 - lift), gy - sh / 2, cx + sw * (1 - lift), gy + sh / 2], fill=(0, 0, 0, 70))
    frame.alpha_composite(lay.filter(ImageFilter.GaussianBlur(2)))
    rig = ch.get("rig")
    if rig:
        rig = str(rig).lower()
        if rig not in _RIG_COLORS: raise ValueError(f"unknown rig '{rig}'. Use 'robot' or 'person' (or give 'image' for a sprite)")
        unit = fig_h / 1.08
        sp, (ax, ay) = _draw_rig(rig, P, F, ch.get("colors"), unit, facing)
        hip_y = gy - 0.465 * unit + P["bob"] * unit
        frame.alpha_composite(sp, (int(cx - ax), int(hip_y - ay)))
    else:
        src = ch.get("image")
        if not src: raise ValueError("a character needs 'rig' (robot|person) or 'image'")
        ck = ("sp", src, int(fig_h))
        if ck not in cache:
            im = _cut_background(Image.open(safe(src))) if str(ch.get("remove_bg", "true")).lower() != "false" else Image.open(safe(src)).convert("RGBA")
            bb = im.getchannel("A").getbbox()
            if not bb: raise ValueError(f"character image '{src}' is fully transparent after background removal")
            im = im.crop(bb); cache[ck] = im.resize((max(int(im.width * fig_h / im.height), 1), max(int(fig_h), 1)), Image.LANCZOS)
        sp = cache[ck]; rot = -math.degrees(P["sway"] + P["tilt"] * 0.5 + P["lean"] * 0.5)
        if rot: sp = sp.rotate(rot, resample=Image.BICUBIC, expand=True)
        if facing < 0: sp = sp.transpose(Image.FLIP_LEFT_RIGHT)
        py = gy - sp.height + P["bob"] * fig_h; px = cx - sp.width / 2
        frame.alpha_composite(sp, (max(int(px), 0), max(int(py), 0)), (max(int(-px), 0), max(int(-py), 0))) if (px < W and py < H and px + sp.width > 0 and py + sp.height > 0) else None


_SCENE_DOC = (
    "Render an ANIMATED scene to .gif or .mp4 from a JSON spec: animated background layers at the bottom, characters above them, optional layers above characters (like Photoshop layers). "
    "Write the JSON with write_file first (e.g. media/scene.json) and pass spec_file. Spec: {size:[w,h], fps, duration (seconds), audio (optional voice track, mp4 only), music (optional background music file, mp4 only), music_volume (0 to 1, default 0.4), layers:[bottom..top], characters:[...]}. "
    "Layer types: gradient{colors:[..],motion:'colorcycle',period}, solid{color}, image{src,motion:static|scroll|pan|zoom|bob|sway,speed,dx,dy,zoom,period}, clouds{count,speed,color}, stars{count}, "
    "rain{count}, snow{count}, waves{y,amp,freq,speed,color,alpha}, hills{same}, sun|moon{x,y,r,arc:true}, ground{y,color,scroll}; set above:true on a layer to draw it over the characters. "
    "Character: {rig:'robot'|'person', colors:{body,accent,skin,shirt,pants,hair...}, x:0-1, y:ground line 0-1, scale:height fraction of canvas, mood:happy|sad|surprised|angry, "
    "steps:[{action:idle|walk|run|wave|jump|dance|talk|bow, dur:seconds, to_x:0-1, talk:true, mood}]} or {image:'path.png'} for a sprite. Robots/persons have articulated arms, legs, tilting head, blinking eyes, eyebrows and a moving mouth. "
    'Example: {"size":[640,360],"fps":12,"layers":[{"type":"gradient","colors":["#87ceeb","#ffd6a5"],"motion":"colorcycle","period":8},{"type":"clouds","count":5,"speed":0.03},'
    '{"type":"hills","y":0.62,"color":"#4caf50","speed":0.02},{"type":"ground","y":0.8,"scroll":0.3}],"characters":[{"rig":"robot","x":0.1,"y":0.8,"scale":0.5,'
    '"steps":[{"action":"walk","dur":3,"to_x":0.6},{"action":"wave","dur":2,"talk":true,"mood":"happy"}]}]}')


def _repair(v):
    out, stack, q, esc, bs = [], [], None, False, False
    pair = {"{": "}", "[": "]"}
    for ch in v:
        if not q and bs:
            bs = False
            if ch in "ntr": continue
        if q:
            out.append(ch)
            if esc: esc = False
            elif ch == "\\": esc = True
            elif ch == q: q = None
            continue
        if ch in "\"'": q = ch; out.append(ch)
        elif ch in pair: stack.append(pair[ch]); out.append(ch)
        elif ch in "}]":
            if stack: out.append(stack.pop())
        elif ch == "\\": bs = True
        else: out.append(ch)
    if q: out.append(q)
    out.extend(reversed(stack))
    return "".join(out)


def _loose(v):
    if not isinstance(v, str): return v
    v = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", v.strip()).strip()
    last = None
    for cand in (v, _repair(v)):
        for fn in (json.loads, ast.literal_eval, lambda t: ast.literal_eval(re.sub(r"\bnull\b", "None", re.sub(r"\bfalse\b", "False", re.sub(r"\btrue\b", "True", t))))):
            try: return fn(cand)
            except Exception as e: last = e
    raise last

_TYPE_ALIAS = {"cloud": "clouds", "star": "stars", "hill": "hills", "wave": "waves", "sky": "gradient", "color": "solid", "colour": "solid"}

_STEP_ALIAS = {"duration": "dur", "seconds": "dur", "time": "dur", "x_end": "to_x", "end_x": "to_x", "x_to": "to_x", "target_x": "to_x", "x_target": "to_x", "end": "to_x"}


def _normalize_scene(S):
    for L in S.get("layers") or []:
        if not isinstance(L, dict): continue
        if "type" not in L:
            for a in ("kind", "name", "layer"):
                if isinstance(L.get(a), str): L["type"] = L.pop(a); break
            else: L["type"] = "gradient" if "colors" in L else "image" if "src" in L else "solid" if "color" in L else ""
        L["type"] = _TYPE_ALIAS.get(str(L["type"]).lower(), str(L["type"]).lower())
        if str(L.get("motion", "")).lower().replace("_", "").replace("-", "") == "colorcycle": L["motion"] = "colorcycle"
    for C in S.get("characters") or []:
        if not isinstance(C, dict): continue
        if "rig" not in C and "image" not in C:
            for a in ("type", "kind", "name", "character", "style"):
                if str(C.get(a, "")).lower() in ("robot", "person", "human"): C["rig"] = "person" if str(C[a]).lower() == "human" else str(C[a]).lower(); break
        if "rig" not in C and "image" not in C: C["rig"] = "robot"
        steps = [st for st in (C.get("steps") or C.get("actions") or []) if isinstance(st, dict)]
        for i, st in enumerate(steps):
            for k in list(st):
                nk = _STEP_ALIAS.get(k)
                if nk and nk not in st: st[nk] = st.pop(k)
            if "x" in st:
                if i == 0 and "x" not in C: C["x"] = st["x"]
                st.pop("x")
        C["steps"] = steps
    return S


@tool(_SCENE_DOC, path=("string", "Output path ending in .gif or .mp4"),
      spec_file=("string", "Path of the scene JSON file (preferred)", "opt"), spec=("string", "Scene JSON as text (alternative to spec_file)", "opt"),
      layers=("string", "Alternative to spec: the layers list as JSON", "opt"), characters=("string", "Alternative to spec: the characters list as JSON", "opt"),
      size=("string", "[width, height]", "opt"), fps=("string", "frames per second", "opt"), duration=("string", "seconds", "opt"), audio=("string", "audio path (mp4 only)", "opt"))
def make_scene(path="", spec_file="", spec="", layers="", characters="", size="", fps="", duration="", audio="", **_ignored):
    need("PIL")
    import tempfile
    import time
    from PIL import Image
    path = path or str(_ignored.get("output") or _ignored.get("file") or _ignored.get("filename") or "")
    spec = spec or _ignored.get("json") or _ignored.get("scene") or _ignored.get("spec_json") or ""
    try:
        if isinstance(spec, dict): S = spec
        elif spec_file: S = _loose(safe(spec_file).read_text(encoding="utf-8"))
        elif spec: S = _loose(spec)
        elif layers or characters:
            S = {"layers": _loose(layers) or [], "characters": _loose(characters) or []}
            for k, v in (("size", size), ("fps", fps), ("duration", duration), ("audio", audio)):
                if v not in ("", None): S[k] = _loose(v) if k != "audio" else v
        else: return "ERROR: give spec_file (write the JSON with write_file first), spec, or layers/characters"
    except Exception as e: return (f"ERROR: cannot read the scene ({type(e).__name__}: {e}). If the file does not exist, create it with write_file first. "
                                   "If it is invalid, write STRICT JSON (double quotes, true/false, no comments) to a NEW file name such as media/scene_v2.json and call make_scene with that spec_file.")
    if not isinstance(S, dict): return "ERROR: the scene JSON must be an object"
    S = _normalize_scene(S)
    path = path or str(S.get("path") or S.get("output") or "")
    if not path: return "ERROR: 'path' is required: the output file ending in .gif or .mp4. Call make_scene again with the exact output path from the task (for example media/sunset.mp4)."
    out = safe(path); ext = out.suffix.lower()
    if ext not in (".gif", ".mp4"): return "ERROR: path must end in .gif or .mp4"
    if ext == ".mp4": need("ffmpeg")
    layers, chars = list(S.get("layers") or []), list(S.get("characters") or [])
    if not layers and not chars: return "ERROR: the scene needs at least one layer or character"
    size = S.get("size") or ([1280, 720] if ext == ".mp4" else [640, 360])
    try: W, H = max(int(size[0]) // 2 * 2, 64), max(int(size[1]) // 2 * 2, 64)
    except Exception: return "ERROR: size must be [width, height]"
    fps = int(min(max(_f(S, "fps", 24 if ext == ".mp4" else 12), 1), 30))
    audio = S.get("audio") if ext == ".mp4" else None
    try:
        tls = [_timeline(c, _f(S, "duration", 4)) for c in chars]
        if audio:
            if not safe(audio).is_file(): return f"ERROR: audio file not found: {audio}"
        if S.get("duration") is not None: total = max(_f(S, "duration", 4), 0.5)
        elif audio: total = _audio_secs(safe(audio))
        elif tls: total = max(max(tl[1] for tl in tls), 1.0)
        else: total = 4.0
        n = int(round(total * fps)); cap_n = 900 if ext == ".mp4" else 300
        if n > cap_n: return f"ERROR: {n} frames is too many (max {cap_n}); reduce duration or fps"
        order = sorted(range(len(chars)), key=lambda i: _f(chars[i], "y", 0.8))
        cache = {}
        def render(k):
            t = k / fps; fr = Image.new("RGBA", (W, H), (0, 0, 0, 255))
            for L in layers:
                if not L.get("above"): fr.alpha_composite(_layer_render(L, t, W, H, total, cache))
            for i in order: _draw_character(fr, chars[i], i, tls[i][0], t, W, H, cache)
            for L in layers:
                if L.get("above"): fr.alpha_composite(_layer_render(L, t, W, H, total, cache))
            return fr.convert("RGB")
        out.parent.mkdir(parents=True, exist_ok=True); t_start = time.time()
        if ext == ".gif":
            idxs = sorted({int(i * (n - 1) / 5) for i in range(6)}) if n > 1 else [0]
            samples = [render(i) for i in idxs]
            strip = Image.new("RGB", (W, H * len(samples)))
            for i, im in enumerate(samples): strip.paste(im, (0, i * H))
            pal = strip.quantize(256, method=Image.MEDIANCUT, dither=Image.NONE)
            q = [render(k).quantize(palette=pal, dither=Image.NONE) for k in range(n)]
            q[0].save(out, save_all=True, append_images=q[1:], duration=int(1000 / fps), loop=0, disposal=2)
        else:
            cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(fps), "-i", "-"]
            if audio: cmd += ["-i", str(safe(audio))]
            cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "20"] + (["-c:a", "aac", "-shortest"] if audio else []) + [str(out)]
            with tempfile.TemporaryFile() as errf:              # stderr to a file: a chatty ffmpeg can never fill a pipe and deadlock
                pr = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=errf)
                try:
                    for k in range(n): pr.stdin.write(render(k).tobytes())
                    pr.stdin.close()
                except BrokenPipeError: pass
                pr.wait(); errf.seek(0); err = errf.read().decode("utf-8", "replace")
            if pr.returncode != 0: return f"ERROR: ffmpeg failed: {err[-600:]}"
    except (ValueError, KeyError, TypeError) as e: return f"ERROR: bad scene spec: {type(e).__name__}: {e}"
    except MissingDependency: raise
    except Exception as e: return f"ERROR: {type(e).__name__}: {e}"
    msg = f"created {ext[1:].upper()} {path}: {n} frames @ {fps} fps, {W}x{H}, {total:.1f}s, {len(layers)} layers, {len(chars)} characters, {out.stat().st_size // 1024} KB, rendered in {time.time() - t_start:.1f}s"
    return _music_tail(msg, out, ext, S)


_QS_ALIAS = {"star": "stars", "cloud": "clouds", "hill": "hills", "mountain": "hills", "mountains": "hills", "wave": "waves", "sea": "waves", "ocean": "waves", "water": "waves",
            "grass": "ground", "floor": "ground", "road": "ground", "land": "ground", "sunset": "sun", "sunrise": "sun", "rain": "rain", "snowfall": "snow"}

_QS_ORDER = ("stars", "sun", "moon", "clouds", "hills", "waves", "ground", "rain", "snow")


@tool("Create an animated scene (GIF or MP4) WITHOUT writing any JSON. Example: make_quick_scene(path='media/sunset.mp4', sky='orange,purple', elements='clouds,hills,sun,ground', "
      "character='robot', actions='walk:3:0.8, wave:2:talk', mood='happy', duration='6'). sky = 1-4 colors that blend slowly; elements = any of clouds,stars,rain,snow,hills,waves,sun,moon,ground; "
      "character = robot, person, 'robot,person' or empty; actions = comma list of action:seconds:target_x(0 to 1):talk (all but the action are optional) with actions idle,walk,run,wave,jump,dance,talk,bow; "
      "mood = happy|sad|surprised|angry; background_image = optional picture path (scrolls); size like 1280x720. Robots/persons move arms, legs, head, eyes, eyebrows and mouth.",
      path=("string", "Output path ending in .gif or .mp4"), sky=("string", "colors, e.g. orange,purple", "opt"), elements=("string", "comma list: clouds,stars,rain,snow,hills,waves,sun,moon,ground", "opt"),
      character=("string", "robot, person, or both separated by comma", "opt"), actions=("string", "e.g. walk:3:0.8, wave:2:talk, jump:1.2", "opt"), mood=("string", "happy|sad|surprised|angry", "opt"),
      duration=("string", "seconds (default: total of actions)", "opt"), size=("string", "e.g. 1280x720", "opt"), fps=("string", "frames per second", "opt"),
      background_image=("string", "optional background picture", "opt"), audio=("string", "optional voice track path (mp4 only)", "opt"),
      music=("string", "optional background music file (mp4 only)", "opt"), music_volume=("string", "music volume 0-1, default 0.4", "opt"))
def make_quick_scene(path="", sky="orange,purple", elements="clouds,ground", character="robot", actions="walk:3, wave:2:talk", mood="",
                     duration="", size="", fps="", background_image="", audio="", music="", music_volume="", **_ignored):
    path = path or str(_ignored.get("output") or _ignored.get("file") or "")
    if not path: return "ERROR: 'path' is required: the output file ending in .gif or .mp4. Call again with the exact output path from the task (for example media/sunset.mp4)."
    if music and not safe(music).is_file(): return f"ERROR: music file not found: {music}. Do not retry with another name: the user must put the file there or give its real path."
    if music and not str(path).lower().endswith(".mp4"): return "ERROR: music needs an .mp4 output path (GIFs cannot contain sound). Use the .mp4 path from the task."
    steps, total = [], 0.0
    for tok in [t for t in str(actions or "").split(",") if t.strip()]:
        parts = [x.strip() for x in tok.strip().split(":")]; act = parts.pop(0).lower(); st = {"action": act, "dur": 2.0}
        nums = [x for x in parts if x.replace(".", "", 1).isdigit()]
        if nums: st["dur"] = float(nums.pop(0))
        if nums: st["to_x"] = float(nums.pop(0))
        if "talk" in parts: st["talk"] = True
        steps.append(st); total += st["dur"]
    total = _f({"d": duration}, "d", 0) or max(total, 3.0)
    els, bad = [], []
    for e in [x.strip().lower() for x in str(elements or "").split(",") if x.strip()]:
        e = _QS_ALIAS.get(e, e)
        (els if e in _QS_ORDER else bad).append(e)
    layers = []
    cols = [c.strip() for c in str(sky or "").split(",") if c.strip()]
    if background_image: layers.append({"type": "image", "src": background_image, "motion": "scroll", "speed": 0.05})
    elif cols: layers.append({"type": "gradient", "colors": cols * 2 if len(cols) == 1 else cols, "motion": "colorcycle", "period": 2 * total if len(cols) == 2 else total})
    moving = any(s_["action"] in ("walk", "run") for s_ in steps)
    for e in _QS_ORDER:
        if e not in els: continue
        L = {"type": e}
        if e in ("sun", "moon"): L["arc"] = True
        if e == "hills": L.update(y=0.62, speed=0.02)
        if e == "ground": L.update(y=0.8, scroll=0.2 if moving else 0)
        if e == "waves": L.update(y=0.82, color="#1e5aa8", alpha=230)
        if e in ("rain", "snow"): L["above"] = True
        layers.append(L)
    names = [c.strip().lower() for c in str(character or "").split(",") if c.strip()]
    chars = []
    for i, nm in enumerate(names):
        c = {"rig": nm if nm in _RIG_COLORS else "robot", "x": 0.12 if len(names) == 1 else 0.12 + 0.6 * i / (len(names) - 1), "y": 0.84 if "ground" in els else 0.82,
             "scale": 0.5, "steps": [dict(s_) for s_ in steps] or [{"action": "idle", "dur": total}]}
        if mood: c["mood"] = mood
        chars.append(c)
    S = {"layers": layers, "characters": chars, "duration": total}
    if size:
        try: w_, h_, *_rest = [int(float(v)) for v in str(size).lower().replace("[", "").replace("]", "").replace("x", ",").split(",") if v.strip()]; S["size"] = [w_, h_]
        except Exception: return "ERROR: size must look like 1280x720"
    if fps: S["fps"] = fps
    if audio: S["audio"] = audio
    if music: S["music"] = music; S["music_volume"] = music_volume or 0.4
    res = make_scene(path=path, spec=S)
    return res + (f" | ignored unknown element(s) {bad}; valid: " + ", ".join(_QS_ORDER) if bad else "")
