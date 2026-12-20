"""Pre-flight capability checks before a task starts."""
import json
import os
import re
import shutil
import urllib.error
import urllib.request

from .core import CFG, ROOT
from .deps import DEPS, have, install_hint, install_package, stt_key

# ---------------------------------------------------------------- preflight
GRANTED = set()

_NEEDS = [  # (capability, regex tested against the lower-cased task)
    ("gif", r"\bgif\b|گیف"),
    ("video", r"\bvideos?\b|ویدیو|ویدئو|فیلم|\bclips?\b|کلیپ|slideshow"),
    ("camera", r"\bcamera\b|\bwebcam\b|دوربین"),
    ("image", r"image|picture|photo|logo|poster|draw|تصویر|عکس|لوگو|پوستر|نقاشی|\bgif\b|گیف|animation|انیمیشن|background|پس.?زمینه|character|کاراکتر|ربات|robot"),
    ("tts", r"text.to.speech|\btts\b|narrat|\bvoices?\b|read aloud|speak aloud|روایت|بخوان|گفتار|دوبله"),
    ("stt", r"transcri|speech.to.text|\bstt\b|microphone|\bmic\b|listen_voice|رونویسی|تبدیل صدا"),
    ("music", r"music|soundtrack|موزیک|موسیقی|آهنگ"), ("pdf", r"\bpdf\b"), ("docx", r"\bdocx?\b|\bword\b|ورد"), ("xlsx", r"xlsx|excel|spreadsheet|اکسل"),
    ("pptx", r"pptx|powerpoint|\bslides?\b|پاورپوینت|اسلاید"), ("chart", r"\bcharts?\b|\bplots?\b|\bgraphs?\b|نمودار"),
]


_CAP_DEPS = {"music": ["ffmpeg"], "gif": ["PIL"], "video": ["ffmpeg"], "camera": ["ffmpeg"], "pdf": ["reportlab"], "docx": ["docx"], "xlsx": ["openpyxl"],
             "pptx": ["pptx"], "chart": ["matplotlib"]}


def image_status():
    base = CFG["image_url"].rstrip("/")
    try:
        if not base.startswith(("http://", "https://")): raise ValueError("image_url must be an http(s) URL")
        with urllib.request.urlopen(base, timeout=3):
            pass
    except urllib.error.HTTPError: pass
    except Exception as e: return False, f"not reachable at {base} ({type(e).__name__})"
    if CFG["image_backend"] != "a1111" or CFG["image_model"]: return True, "ready"
    try:
        with urllib.request.urlopen(base + "/sdapi/v1/options", timeout=5) as response:
            opts = json.loads(response.read())
        if isinstance(opts, dict) and "model" in opts and not opts["model"]:
            return False, "reachable, but no model is selected/downloaded in Draw Things"
        return True, f"ready (model: {opts.get('model') or 'default'})" if isinstance(opts, dict) else "ready"
    except Exception:
        return True, "reachable"


_GEN_EN = (r"(?:generat\w*|creat\w*|mak(?:e|ing)|design\w*|draw\w*|render\w*|paint\w*|produc\w*|illustrat\w*)\s+(?:[\w'-]+\s+){0,3}?"
           r"(?:images?|pictures?|photos?|artworks?|illustrations?|logos?|posters?|icons?|wallpapers?|banners?|avatars?|mascots?|drawings?|paintings?|sprites?)\b")
_GEN_FA = (r"(?:تصویر|تصاویر|عکس|لوگو|پوستر|نقاشی|آیکون)\S*\s+(?:\S+\s+){0,4}?(?:بساز|تولید|طراحی|بکش|درست|ایجاد|رسم)"
           r"|(?:بساز|تولید|طراحی|بکش|درست کن|ایجاد|رسم)\S*\s+(?:\S+\s+){0,3}?(?:تصویر|تصاویر|عکس|لوگو|پوستر|نقاشی|آیکون)")
_IMG_NOUN = r"\bimages?\b|pictures?|photos?|logo|poster|\bdraw\b|illustrat|animation|\bgif\b|تصویر|عکس|لوگو|پوستر|نقاشی|انیمیشن|گیف"
_CODE_CTX = (r"\.(?:py|js|ts|sh|rb|go|rs|java|cpp|php)\b|\bscripts?\b|\bcode\b|\bprograms?\b|\bfunctions?\b|\bcli\b|stdin|argv|\bapis?\b|https?://|\burls?\b|"
             r"scrap|crawl|fetch|download|\brequests?\b|\bjson\b|\bparse|اسکریپت|برنامه|\bکد\b|دانلود|استخراج|بگیر|"
             r"\bhtml\b|\bcss\b|javascript|\bweb ?sites?\b|\bweb ?pages?\b|landing page|front-?end|\bui\b|\breact\b|\bvue\b")


_IMG_READ = r"\b(?:inspect|analy[sz]e|describe|read|see|look\s+at|what(?:'s|\s+is)\s+in)\s+(?:the\s+|this\s+|my\s+)?(?:images?|pictures?|photos?|camera|webcam)\b"


def _detect(low):
    """Capabilities a task needs. The image backend is only needed to GENERATE images, not when a program merely fetches or handles them."""
    caps = [c for c, rx in _NEEDS if c != "image" and re.search(rx, low)]
    if re.search(_GEN_EN, low) or re.search(_GEN_FA, low) or (
        re.search(_IMG_NOUN, low) and "camera" not in caps and not re.search(_IMG_READ, low) and not re.search(_CODE_CTX, low)
    ):
        caps.append("image")
    return caps


def _show_capabilities(caps, keys, img):
    print("\n🔎 preflight: what this task needs")
    for k in keys: print(f"   {'✅' if have(k) else '❌'} {DEPS[k][1]}")
    if "tts" in caps: print(f"   {'✅' if (shutil.which('say') or shutil.which('piper')) else '❌'} text-to-speech (macOS say or piper)")
    if img is not None: print(f"   {'✅' if img[0] else '❌'} image backend {CFG['image_url']}: {img[1]}")


def _requested_actions(caps, img):
    wants = [f"read and write files inside {ROOT}"]
    if img is not None: wants.append(f"send image requests to {CFG['image_url']} (local)")
    if "camera" in caps: wants.append("capture a frame from the local camera")
    if "stt" in caps: wants.append("record microphone audio / transcribe speech")
    if "gif" in caps: wants.append("render GIF frames locally with Pillow")
    if "video" in caps: wants.append("run ffmpeg locally to render video")
    if "tts" in caps: wants.append("generate speech with macOS say / piper")
    return wants


def _authorize(wants):
    key = (str(ROOT), tuple(wants))
    if key not in GRANTED:
        print("   this task will:\n" + "\n".join(f"     - {w}" for w in wants))
        if not (CFG["yes"] or input("   allow? [y/N] ").strip().lower() == "y"): return False
        GRANTED.add(key)
    return True


def _missing_dependency_notes(keys):
    notes = []
    for k in [k for k in keys if not have(k)]:
        print("   " + install_package(DEPS[k][1]))
        if not have(k):
            if input(f"   {DEPS[k][1]} is still missing. Continue without it? [y/N] ").strip().lower() != "y": return None
            notes.append(f"UNAVAILABLE: {DEPS[k][1]} (do not use tools that need it; tell the user the install command: {install_hint(k)})")
    return notes


def _check_tts(caps, notes):
    if "tts" in caps and not (shutil.which("say") or shutil.which("piper")):
        if input("   no text-to-speech engine found. Continue without speech? [y/N] ").strip().lower() != "y": return None
        notes.append("UNAVAILABLE: text-to-speech (do not call text_to_speech)")
    return True


def _check_image(img, notes):
    while img is not None and not img[0]:
        print("      → open Draw Things, turn on the API Server (port 7860) and select/download a model")
        ans = input("      [Enter] retry   [s] skip (use existing images only)   [q] cancel > ").strip().lower()
        if ans == "q": return False
        if ans == "s":
            notes.append("IMAGE BACKEND UNAVAILABLE: do NOT call generate_image. Use only image files that already exist in the workspace; if none exist, ask the user with ask_user for their paths.")
            break
        img = image_status()
        print(f"   {'✅' if img[0] else '❌'} image backend: {img[1]}")
    if img is not None and img[0]: notes.append(f"PREFLIGHT: image backend {img[1]}")
    return True


def preflight(task):
    """Check requirements BEFORE the agents start. Returns '' (nothing needed), a note appended to the task, or None (user cancelled)."""
    caps = _detect(task.lower())
    if not caps: return ""
    keys = [key for capability in caps for key in _CAP_DEPS.get(capability, [])]
    if "stt" in caps and not (CFG.get("stt_url") or os.getenv("STT_URL") or os.getenv("OPENAI_API_KEY")):
        keys.append(stt_key())
    keys = list(dict.fromkeys(keys))
    img = image_status() if "image" in caps else None
    _show_capabilities(caps, keys, img)
    wants = _requested_actions(caps, img)
    if not _authorize(wants): return None
    notes = _missing_dependency_notes(keys)
    if notes is None or not _check_tts(caps, notes) or not _check_image(img, notes): return None
    return ("\n\n[preflight] " + " | ".join(notes)) if notes else ""
