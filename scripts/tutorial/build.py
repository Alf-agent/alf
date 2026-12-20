#!/usr/bin/env python3
"""Build docs/tutorial/index.html: one self-contained, offline tutorial player.

Reads docs/tutorial/steps_user.json and docs/tutorial/steps_admin.json (a track
is skipped when its file is missing), inlines each step's terminal SVG, and
writes a single HTML file with no external fonts, scripts, or network requests.

Usage:
    python3 scripts/tutorial/build.py
    python3 scripts/tutorial/build.py --user other.json --admin other.json --out /tmp/x.html
Standard library only.
"""

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
TUT = ROOT / "docs" / "tutorial"
PLAYER = HERE / "player"

TRACKS = [
    ("user", "For users", TUT / "steps_user.json"),
    ("admin", "For admins", TUT / "steps_admin.json"),
]
FIELDS = ("id", "title", "caption", "try", "shot")


def rel(path):
    try:
        return path.relative_to(ROOT)
    except ValueError:
        return path


def load_steps(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and isinstance(data.get("steps"), list):
        data = data["steps"]
    if not isinstance(data, list):
        raise ValueError("expected a JSON list of steps")
    steps = []
    for number, raw in enumerate(data, 1):
        if not isinstance(raw, dict):
            raise ValueError(f"step {number} is not an object")
        missing = [f for f in FIELDS if f not in raw]
        if missing:
            raise ValueError(f"step {number} is missing {', '.join(missing)}")
        steps.append({f: "" if raw[f] is None else str(raw[f]) for f in FIELDS})
    return steps


# Remove anything that could execute, load, or reach the network from an SVG.
_STRIP = [
    (re.compile(r"<!--.*?-->", re.S), ""),
    (re.compile(r"<script\b.*?</script\s*>", re.I | re.S), ""),
    (re.compile(r"<(foreignObject|iframe|object|embed)\b.*?</\1\s*>", re.I | re.S), ""),
    (re.compile(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I), ""),
    (re.compile(r"\s+xmlns(:[\w-]+)?\s*=\s*(\"[^\"]*\"|'[^']*')"), ""),
    (re.compile(r"\s(href|xlink:href|src)\s*=\s*(\"|')\s*(javascript:|https?:|//|data:)[^\"']*\2", re.I), ""),
    (re.compile(r"@import[^;]*;", re.I), ""),
    (re.compile(r"url\(\s*['\"]?\s*(https?:|//)[^)]*\)", re.I), "none"),
]
_ROOT_SIZE = re.compile(r"\s(width|height)\s*=\s*(\"[^\"]*\"|'[^']*')")


def clean_svg(raw):
    """Return a sanitized inline <svg> string, or None if no SVG is found."""
    lower = raw.lower()
    start, end = lower.find("<svg"), lower.rfind("</svg>")
    if start < 0 or end < 0:
        return None
    svg = raw[start:end + len("</svg>")]
    for pattern, repl in _STRIP:
        svg = pattern.sub(repl, svg)
    # Let CSS size the drawing: drop the fixed pixel width/height on the root tag.
    root_end = svg.index(">") + 1
    root = _ROOT_SIZE.sub("", svg[:root_end])
    return root + svg[root_end:]


def build_tracks(sources):
    out_tracks = []
    for key, label, path in sources:
        if not path.exists():
            print(f"skip: {rel(path)} not found")
            continue
        try:
            steps = load_steps(path)
        except (ValueError, json.JSONDecodeError) as exc:
            sys.exit(f"error: {rel(path)}: {exc}")
        out = []
        for number, step in enumerate(steps, 1):
            svg = None
            shot = (TUT / step["shot"]).resolve()
            if TUT.resolve() not in shot.parents:
                print(f"warn: {key} step {number}: shot path leaves docs/tutorial, ignored")
            elif not shot.is_file():
                print(f"warn: {key} step {number}: missing {step['shot']}")
            else:
                svg = clean_svg(shot.read_text(encoding="utf-8"))
                if svg is None:
                    print(f"warn: {key} step {number}: {step['shot']} has no <svg>")
            out.append({**step, "svg": svg})
        out_tracks.append({"key": key, "label": label, "steps": out})
        print(f"track {key}: {len(out)} steps from {rel(path)}")
    return {"tracks": out_tracks}


def js_json(obj):
    """Serialize for a <script> block: JSON that cannot close the tag or open a comment."""
    text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    text = text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return text.replace("</", "<\\/").replace("<!--", "\\u003c!--")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--user", type=Path, help="user steps JSON (default docs/tutorial/steps_user.json)")
    parser.add_argument("--admin", type=Path, help="admin steps JSON (default docs/tutorial/steps_admin.json)")
    parser.add_argument("--out", type=Path, default=TUT / "index.html", help="output file")
    args = parser.parse_args()

    tracks = list(TRACKS)
    if args.user:
        tracks[0] = ("user", tracks[0][1], args.user.resolve())
    if args.admin:
        tracks[1] = ("admin", tracks[1][1], args.admin.resolve())

    data = build_tracks(tracks)
    if not data["tracks"]:
        print("note: no steps files found; writing an empty player")

    parts = {
        "CSS": (PLAYER / "style.css").read_text(encoding="utf-8"),
        "JS": (PLAYER / "app.js").read_text(encoding="utf-8"),
        "DATA": js_json(data),
    }
    if "</script" in parts["JS"].lower() or "</style" in parts["CSS"].lower():
        sys.exit("error: player source contains a closing tag")

    template = (PLAYER / "index.html").read_text(encoding="utf-8")
    html = re.sub(r"/\*@(CSS|JS|DATA)\*/", lambda m: parts[m.group(1)], template)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(html, encoding="utf-8")
    print(f"wrote {args.out} ({len(html.encode('utf-8')) // 1024} KiB)")


if __name__ == "__main__":
    main()
