"""Pre-flight capability checks before a task starts."""
import json
import re
import shutil
from .core import CFG, ROOT
from .deps import DEPS, have, install_hint, install_package, stt_key

# ---------------------------------------------------------------- preflight
GRANTED = set()

_NEEDS = [  # (capability, regex tested against the lower-cased task)
    ("gif", r"\bgif\b|گیف"),
    ("video", r"video|ویدیو|ویدئو|فیلم|clip|کلیپ|slideshow"),
    ("image", r"image|picture|photo|logo|poster|draw|تصویر|عکس|لوگو|پوستر|نقاشی|\bgif\b|گیف|animation|انیمیشن|background|پس.?زمینه|character|کاراکتر|ربات|robot"),
    ("tts", r"text.to.speech|\btts\b|narrat|voice|read aloud|روایت|بخوان|گفتار|دوبله"),
    ("stt", r"transcri|speech.to.text|\bstt\b|رونویسی|تبدیل صدا"),
    ("music", r"music|soundtrack|موزیک|موسیقی|آهنگ"), ("pdf", r"\bpdf\b"), ("docx", r"\bdocx?\b|\bword\b|ورد"), ("xlsx", r"xlsx|excel|spreadsheet|اکسل"),
    ("pptx", r"pptx|powerpoint|slides?\b|پاورپوینت|اسلاید"), ("chart", r"chart|\bplot\b|graph|نمودار"),
]

_CAP_DEPS = {"music": ["ffmpeg"], "gif": ["PIL"], "video": ["ffmpeg"], "pdf": ["reportlab"], "docx": ["docx"], "xlsx": ["openpyxl"],
             "pptx": ["pptx"], "chart": ["matplotlib"]}


def image_status():
    import urllib.error
    base = CFG["image_url"].rstrip("/")
    try: urllib.request.urlopen(base, timeout=3)
    except urllib.error.HTTPError: pass
    except Exception as e: return False, f"not reachable at {base} ({type(e).__name__})"
    if CFG["image_backend"] != "a1111" or CFG["image_model"]: return True, "ready"
    try:
        with urllib.request.urlopen(base + "/sdapi/v1/options", timeout=5) as o: opts = json.loads(o.read())
        if isinstance(opts, dict) and "model" in opts and not opts["model"]:
            return False, "reachable, but no model is selected/downloaded in Draw Things"
        return True, f"ready (model: {opts.get('model') or 'default'})" if isinstance(opts, dict) else "ready"
    except Exception:
        return True, "reachable"


def preflight(task):
    """Check requirements BEFORE the agents start. Returns '' (nothing needed), a note appended to the task, or None (user cancelled)."""
    low = task.lower()
    caps = [c for c, rx in _NEEDS if re.search(rx, low)]
    if not caps: return ""
    keys = []
    for c in caps: keys += _CAP_DEPS.get(c, [])
    if "stt" in caps: keys.append(stt_key())
    keys = list(dict.fromkeys(keys))
    img = image_status() if "image" in caps else None
    print("\n🔎 preflight: what this task needs")
    for k in keys: print(f"   {'✅' if have(k) else '❌'} {DEPS[k][1]}")
    if "tts" in caps: print(f"   {'✅' if (shutil.which('say') or shutil.which('piper')) else '❌'} text-to-speech (macOS say or piper)")
    if img is not None: print(f"   {'✅' if img[0] else '❌'} image backend {CFG['image_url']}: {img[1]}")
    wants = [f"read and write files inside {ROOT}"]
    if img is not None: wants.append(f"send image requests to {CFG['image_url']} (local)")
    if "gif" in caps: wants.append("render GIF frames locally with Pillow")
    if "video" in caps: wants.append("run ffmpeg locally to render video")
    if "tts" in caps: wants.append("generate speech with macOS say / piper")
    key = (str(ROOT), tuple(wants))
    if key not in GRANTED:
        print("   this task will:\n" + "\n".join(f"     - {w}" for w in wants))
        if not (CFG["yes"] or input("   allow? [y/N] ").strip().lower() == "y"): return None
        GRANTED.add(key)
    notes = []
    for k in [k for k in keys if not have(k)]:
        print("   " + install_package(DEPS[k][1]))
        if not have(k):
            if input(f"   {DEPS[k][1]} is still missing. Continue without it? [y/N] ").strip().lower() != "y": return None
            notes.append(f"UNAVAILABLE: {DEPS[k][1]} (do not use tools that need it; tell the user the install command: {install_hint(k)})")
    if "tts" in caps and not (shutil.which("say") or shutil.which("piper")):
        if input("   no text-to-speech engine found. Continue without speech? [y/N] ").strip().lower() != "y": return None
        notes.append("UNAVAILABLE: text-to-speech (do not call text_to_speech)")
    while img is not None and not img[0]:
        print(f"      → open Draw Things, turn on the API Server (port 7860) and select/download a model")
        ans = input("      [Enter] retry   [s] skip (use existing images only)   [q] cancel > ").strip().lower()
        if ans == "q": return None
        if ans == "s":
            notes.append("IMAGE BACKEND UNAVAILABLE: do NOT call generate_image. Use only image files that already exist in the workspace; if none exist, ask the user with ask_user for their paths.")
            break
        img = image_status()
        print(f"   {'✅' if img[0] else '❌'} image backend: {img[1]}")
    if img is not None and img[0]: notes.append(f"PREFLIGHT: image backend {img[1]}")
    return ("\n\n[preflight] " + " | ".join(notes)) if notes else ""
