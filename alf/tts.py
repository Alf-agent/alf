"""Text-to-speech that sounds like a person, not a machine.

Engines, best first (tts_engine = auto picks the first that is ready):
  kokoro  local neural voice (Kokoro-82M via kokoro-onnx, ~340 MB, runs on CPU, nothing leaves the machine)
  say     macOS voices; a downloaded Premium/Enhanced voice is chosen automatically
  piper   local neural voice when PIPER_MODEL points at a piper .onnx voice
Whatever the engine, replies are rewritten for the ear first (no symbols, paths or URLs read out,
long answers cut to a short spoken summary) and spoken sentence by sentence, so the first words
start quickly and the rest is generated while it talks.
"""
import hashlib
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
import wave
from pathlib import Path

from . import core, settings
from .core import CFG

COMMANDS = core.__dict__.setdefault("COMMANDS", {})

CFG.setdefault("tts_engine", "auto")       # auto | kokoro | say | piper
CFG.setdefault("speak_max_chars", 420)     # longer replies are spoken as a short summary (the full text stays on screen)
settings.SCALARS.update({"tts_engine": "str", "speak_max_chars": "int"})

KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
# Pinned by SHA-256 + size (verified 2026-12-20): a changed or tampered file is rejected, never loaded.
KOKORO_FILES = {
    "kokoro-v1.0.onnx": ("7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5", 325532387),
    "voices-v1.0.bin": ("bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d", 28214398),
}
KOKORO_DEFAULT = "af_heart"                # warm US-English female; try af_bella, am_michael, bf_emma, bm_george
KOKORO_VOICES = {
    "af_heart": "US female, warm (default)", "af_bella": "US female, lively", "af_nicole": "US female, soft/whispery",
    "af_sarah": "US female, calm", "af_sky": "US female, bright", "am_michael": "US male, friendly",
    "am_adam": "US male, deep", "am_puck": "US male, playful", "am_fenrir": "US male, strong",
    "bf_emma": "UK female, clear", "bf_isabella": "UK female, warm", "bm_george": "UK male, classic", "bm_fable": "UK male, storyteller",
}
# Persian: Kokoro and macOS have no Persian voice, so a Piper voice (piper-tts, in-process) is used. All are Iranian
# (fa_IR) voices trained on CC0 (public-domain) data; each .onnx hash matches Hugging Face's LFS SHA-256 (checked 2026-12-20).
# ganji_adabi is the default: the clearest, most natural Tehrani pronunciation of the four (it keeps everyday forms like "برات").
_HF = "https://huggingface.co/rhasspy/piper-voices/resolve/main/fa/fa_IR/"
PERSIAN_VOICES = {
    "fa_IR-ganji_adabi-medium": ("male, clear Tehrani (default)", {
        "fa_IR-ganji_adabi-medium.onnx": ("e9073b41ae65759dcf95778e569c8f3780406dac99549436f6ab8e7d2336ed72", 63516050),
        "fa_IR-ganji_adabi-medium.onnx.json": ("aa430ceebaa7c96d9cd6b1e73231a393901cabb23a1b7f53e8d85178a5ae70c9", 4964)}),
    "fa_IR-ganji-medium": ("male, Tehrani", {
        "fa_IR-ganji-medium.onnx": ("6a98504bb77dc2fd3a863c977d37e67a6a525fdf661917385d569a3ff78e6cae", 63516050),
        "fa_IR-ganji-medium.onnx.json": ("9d3e0c0cf00156d8bf38fb7f96bdfbcb21911b37e062a328da0632e3c2cbc465", 4958)}),
    "fa_IR-reza_ibrahim-medium": ("male, slow and formal (recitation style)", {
        "fa_IR-reza_ibrahim-medium.onnx": ("2651a4faf8cd2ccc3c66d2bfee165a3513e7ad65aabea99773bb756aab7b51ec", 63221984),
        "fa_IR-reza_ibrahim-medium.onnx.json": ("cf082030ba08b2fa75feab74fdcd924f3a3d17e48dbfd4a47b56db645245a6ad", 6481)}),
    "fa_IR-amir-medium": ("male, formal (older default)", {
        "fa_IR-amir-medium.onnx": ("e8c2f4c8381bec787bec81cedf6d0b32ddeb5eaeb136cc1c554014614eefe443", 63221984),
        "fa_IR-amir-medium.onnx.json": ("fd8f253ea8b1233416d13fecc224ac72aede19e6eaf10a8ec9002dae46969130", 6067)}),
}
PERSIAN_DEFAULT = "fa_IR-ganji_adabi-medium"
CFG.setdefault("voice_fa", PERSIAN_DEFAULT)
CFG.setdefault("fa_speed", 1.05)          # Piper length scale: >1 = a little slower, which sounds more natural in Persian
settings.SCALARS.update({"voice_fa": "str", "fa_speed": "float"})


def persian_voice():
    v = str(CFG.get("voice_fa") or PERSIAN_DEFAULT)
    if not v.startswith("fa_IR-"): v = f"fa_IR-{v}-medium"
    return v if v in PERSIAN_VOICES else PERSIAN_DEFAULT


def _voice_url(voice):
    name = voice.split("-")[1]
    return f"{_HF}{name}/medium/"


_KOKORO_LANG = {"a": "en-us", "b": "en-gb", "e": "es", "f": "fr-fr", "h": "hi", "i": "it", "p": "pt-br", "j": "ja", "z": "cmn"}
_NOVELTY = {"albert", "bad news", "bahh", "bells", "boing", "bubbles", "cellos", "wobble", "good news", "jester", "organ",
            "superstar", "trinoids", "whisper", "zarvox", "junior", "ralph", "fred", "kathy"}

_STATE = {"kokoro": None, "piper": {}, "say_voices": None, "fa_tip": False}
_LOAD_LOCK = threading.Lock()


def model_dir(kind="kokoro"):
    return settings.global_dir() / "models" / kind


def persian_ready(voice=None):
    import importlib.util  # pylint: disable=import-outside-toplevel
    files = PERSIAN_VOICES[voice or persian_voice()][1]
    return importlib.util.find_spec("piper") is not None and all(_size_ok(model_dir("piper") / f, files[f][1]) for f in files)


def kokoro_ready():
    import importlib.util  # pylint: disable=import-outside-toplevel
    return importlib.util.find_spec("kokoro_onnx") is not None and all(_size_ok(model_dir() / f, KOKORO_FILES[f][1]) for f in KOKORO_FILES)


def _size_ok(path, size):
    return path.is_file() and path.stat().st_size == size


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""): h.update(block)
    return h.hexdigest()


def _download_verified(url, dest, want_sha, want_size):
    """HTTPS download to a .part file; kept only if size and SHA-256 match the pinned values."""
    name = dest.name
    if not url.startswith("https://"): raise RuntimeError(f"refusing non-https URL: {url}")
    tmp = dest.with_name(name + ".part")
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(tmp, "wb") as out:   # GitHub redirects stay on https
            if not r.geturl().startswith("https://"): raise RuntimeError(f"refusing non-https redirect: {r.geturl()}")
            got = 0
            while block := r.read(1 << 20):
                got += len(block)
                if got > want_size: raise RuntimeError(f"{name} is larger than expected")
                out.write(block)
        if tmp.stat().st_size != want_size or _sha256(tmp) != want_sha:
            raise RuntimeError(f"{name} failed the SHA-256 check (file changed upstream or was tampered with) — not installed")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)


def is_kokoro_voice(v):
    return bool(re.fullmatch(r"[abefhijpz][fm]_[a-z]+", (v or "").strip()))


def _rtl(text):
    return len(re.findall(r"[\u0600-\u06FF]", text)) > len(re.findall(r"[A-Za-z]", text))


def say_voices():
    """[(name, locale)] for macOS `say`, cached."""
    if _STATE["say_voices"] is None:
        out = []
        try:
            for line in subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout.splitlines():
                m = re.match(r"(.+?)\s{2,}([a-z]{2}_[A-Z]{2})\s", line)
                if m: out.append((m.group(1).strip(), m.group(2)))
        except Exception:
            pass
        _STATE["say_voices"] = out
    return _STATE["say_voices"]


def best_say_voice(lang="en"):
    """The most natural installed `say` voice for a language: Premium > Enhanced > (none = system voice)."""
    voices = [(n, loc) for n, loc in say_voices() if loc.startswith(lang + "_") and n.split(" (")[0].lower() not in _NOVELTY]
    for tag in ("(Premium)", "(Enhanced)"):
        hit = sorted((loc not in ("en_US", "en_GB"), n) for n, loc in voices if tag in n)
        if hit: return hit[0][1]
    return ""


def engine_for(text=""):
    """(engine, voice) to use for this text."""
    want = str(CFG.get("tts_engine") or "auto").lower()
    v = str(CFG.get("voice") or "").strip()
    has_say = bool(shutil.which("say"))
    has_piper = bool(shutil.which("piper") and os.getenv("PIPER_MODEL"))
    rtl = _rtl(text)                                   # Persian: Kokoro and macOS have no voice for it
    if rtl:
        if persian_ready(): return "piper", persian_voice()
        if has_say and best_say_voice("fa"): return "say", best_say_voice("fa")
        if has_piper: return "piper", ""
        if not _STATE["fa_tip"]:
            _STATE["fa_tip"] = True
            print("  (no Persian voice installed — /tts install fa — so this reply is not read aloud well)", file=sys.stderr)
    if want == "kokoro" and kokoro_ready() and not rtl: return "kokoro", v if is_kokoro_voice(v) else KOKORO_DEFAULT
    if want == "piper" and has_piper: return "piper", ""
    if want == "say" and has_say: return "say", "" if is_kokoro_voice(v) else v
    if want == "auto":
        if v and not is_kokoro_voice(v) and has_say: return "say", v           # an explicitly chosen macOS voice wins
        if kokoro_ready() and not rtl: return "kokoro", v if is_kokoro_voice(v) else KOKORO_DEFAULT
        if has_say:
            best = best_say_voice("fa" if rtl else "en")
            if best or not has_piper: return "say", best
        if has_piper: return "piper", ""
    if has_say: return "say", "" if is_kokoro_voice(v) else v
    if has_piper: return "piper", ""
    return None, ""


# ---------------------------------------------------------------- text for the ear
_ABBREV = [(r"\be\.g\.", "for example"), (r"\bi\.e\.", "that is"), (r"\betc\.", "and so on"), (r"\bvs\.?\b", "versus"),
           (r"\bapprox\.", "about"), (r"\bw/o\b", "without"), (r"\bw/\b", "with")]


def for_ear(text, max_chars=None):
    """Rewrite already-cleaned text so it sounds natural when spoken."""
    t = str(text or "")
    fa = _rtl(t)
    t = re.sub(r"(?:\b(?:link|url|website|site)|لینک|آدرس)\s*:\s*(?=https?://|www\.)", "", t, flags=re.I)
    t = re.sub(r"https?://\S+|www\.\S+", "لینک روی صفحه" if fa else "the link on screen", t)
    t = re.sub(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b", lambda m: m.group(0).replace("@", " at ").replace(".", " dot "), t)
    t = re.sub(r"(?<![\w])(?:~|\.{1,2})?/(?:[\w.-]+/)+([\w.-]+)", r"\1", t)            # /a/b/c.py -> c.py
    for pat, rep in _ABBREV: t = re.sub(pat, rep, t, flags=re.I)
    t = t.replace("&", " and ").replace("→", " to ").replace("->", " to ").replace("=>", " to ").replace("≈", " about ")
    t = re.sub(r"(\d)\s*[%٪]", r"\1 درصد" if fa else r"\1 percent", t)
    t = re.sub(r"(\d)\s*[-–]\s*(\d)", r"\1 تا \2" if fa else r"\1 to \2", t)
    t = re.sub(r"\s*[•·]\s*", ". ", t)
    t = re.sub(r"\s*[;]\s*", ", ", t)
    t = re.sub(r"[\[\]{}<>\\^]", " ", t)
    t = re.sub(r"\s+([,.!?])", r"\1", re.sub(r"\s+", " ", t)).strip()
    t = re.sub(r"([.!?]){2,}", r"\1", t)
    limit = int(max_chars if max_chars is not None else CFG.get("speak_max_chars") or 0)
    if limit and len(t) > limit:
        out = ""
        for s in sentences(t):
            if out and len(out) + len(s) > limit: break
            out = (out + " " + s).strip()
        if len(out) > limit + 80: out = out[:limit].rsplit(" ", 1)[0] + "…"
        t = out + (" بقیه‌اش روی صفحه است." if fa else " The rest is on screen.")
    return t


def sentences(text):
    parts = re.split(r"(?<=[.!?…])\s+(?=[\"'(\[]?[A-Z0-9\u0600-\u06FF])|(?<=[.!?؟])\s+(?=[\u0600-\u06FF])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def chunks(text, first=50, size=260):
    """Sentence-sized pieces: a short first piece so speech starts fast, then ~size chars each."""
    out, cur = [], ""
    for s in sentences(text):
        while len(s) > size:                                   # one very long sentence: break at a comma
            cut = s.rfind(", ", 0, size)
            cut = cut + 1 if cut > 40 else s.rfind(" ", 0, size)
            if cut <= 0: break
            if cur: out.append(cur); cur = ""
            out.append(s[:cut].strip()); s = s[cut:].strip()
        limit = first if not out else size
        if cur and len(cur) + len(s) + 1 > limit:
            out.append(cur); cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur: out.append(cur)
    return out


# ---------------------------------------------------------------- engines
def _kokoro():
    with _LOAD_LOCK:
        if _STATE["kokoro"] is None:
            from kokoro_onnx import Kokoro  # pylint: disable=import-outside-toplevel
            _STATE["kokoro"] = Kokoro(*(str(model_dir() / f) for f in KOKORO_FILES))
        return _STATE["kokoro"]


def preload():
    """Load the voice model in the background so the first reply isn't delayed (~1.5 s)."""
    if engine_for()[0] == "kokoro" and _STATE["kokoro"] is None:
        threading.Thread(target=lambda: _kokoro() and None, daemon=True, name="alf-tts-load").start()
    if persian_ready() and persian_voice() not in _STATE["piper"]:
        threading.Thread(target=lambda: _piper(persian_voice()) and None, daemon=True, name="alf-tts-load-fa").start()


def _kokoro_speed():
    r = int(CFG.get("speech_rate") or 0)                      # speech_rate is words/minute (macOS `say` units)
    return max(0.7, min(1.4, r / 175)) if r > 0 else 1.0


def kokoro_wav(text, path, voice=KOKORO_DEFAULT):
    import numpy as np  # pylint: disable=import-outside-toplevel
    samples, rate = _kokoro().create(text, voice=voice, speed=_kokoro_speed(), lang=_KOKORO_LANG.get(voice[:1], "en-us"))
    pcm = (np.clip(np.asarray(samples, dtype=np.float32), -1, 1) * 32767).astype("<i2")
    pad = np.zeros(int(rate * 0.12), dtype="<i2")             # a short breath between sentences
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes(np.concatenate([pcm, pad]).tobytes())
    return path


def _piper(voice):
    with _LOAD_LOCK:
        if voice not in _STATE["piper"]:
            from piper import PiperVoice  # pylint: disable=import-outside-toplevel
            d = model_dir("piper")
            _STATE["piper"][voice] = PiperVoice.load(str(d / f"{voice}.onnx"), config_path=str(d / f"{voice}.onnx.json"))
        return _STATE["piper"][voice]


def piper_wav(text, path, voice=""):
    if voice:                                                  # a verified voice from PERSIAN_VOICES, run in-process
        with wave.open(str(path), "wb") as w:
            try:
                from piper.config import SynthesisConfig  # pylint: disable=import-outside-toplevel
                cfg = SynthesisConfig(length_scale=float(CFG.get("fa_speed") or 1.0))
            except Exception:
                cfg = None
            _piper(voice).synthesize_wav(text, w, syn_config=cfg)
        return path
    subprocess.run(["piper", "--model", os.getenv("PIPER_MODEL"), "--output_file", str(path)], input=text, text=True, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return path


def say_cmd(text, voice="", out=None):
    r = int(CFG.get("speech_rate") or 0)
    return ["say", *(["-v", voice] if voice else []), *(["-r", str(r)] if r > 0 else []), *(["-o", str(out)] if out else []), text]


def player_cmd(wav):
    if shutil.which("afplay"): return ["afplay", str(wav)]
    if shutil.which("ffplay"): return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(wav)]
    if shutil.which("aplay"): return ["aplay", "-q", str(wav)]
    return None


def synth_file(text, f):
    """Render text to an audio file with the best engine; returns the raw file written (.wav or .aiff)."""
    eng, voice = engine_for(text)
    if eng == "kokoro": return kokoro_wav(text, f.with_suffix(".wav"), voice)
    if eng == "say":
        raw = f.with_suffix(".aiff"); subprocess.run(say_cmd(text, voice, raw), check=True); return raw
    if eng == "piper": return piper_wav(text, f.with_suffix(".wav"), voice)
    raise RuntimeError("no TTS engine: run /tts install (natural local voice), or use macOS 'say', or piper with PIPER_MODEL")


class Playback:
    """Speaks pieces one after another, synthesizing the next while the current one plays.
    Quacks like a Popen (poll / wait / terminate / kill) so callers can stop it the same way."""

    def __init__(self, pieces, render):
        self._pieces, self._render = pieces, render
        self._stop, self._done = threading.Event(), threading.Event()
        self._proc, self._lock = None, threading.Lock()
        self._dir = Path(tempfile.mkdtemp(prefix="alf_tts_"))
        threading.Thread(target=self._run, daemon=True, name="alf-tts").start()

    def _put(self, q, item):
        while not self._stop.is_set():                          # never block forever once playback was stopped
            try: q.put(item, timeout=0.2); return True
            except queue.Full: continue
        return False

    def _produce(self, q):
        try:
            for i, piece in enumerate(self._pieces):
                if self._stop.is_set(): break
                if not self._put(q, self._render(piece, self._dir / f"{i}.wav")): break
        except Exception as e:                                  # a failed piece ends speech; never crash the caller
            self._put(q, e)
        self._put(q, None)

    def _run(self):
        q = queue.Queue(maxsize=2)
        producer = threading.Thread(target=self._produce, args=(q,), daemon=True)
        producer.start()
        try:
            while not self._stop.is_set():
                item = q.get()
                if item is None or isinstance(item, Exception): break
                cmd = player_cmd(item)
                if not cmd: break
                with self._lock:
                    if self._stop.is_set(): break
                    self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self._proc.wait()
        finally:
            self._stop.set()                                    # the producer stops at its next step
            producer.join(timeout=10)                           # ...then its folder can go
            self._done.set()
            shutil.rmtree(self._dir, ignore_errors=True)

    def poll(self):
        return 0 if self._done.is_set() else None

    def wait(self, timeout=None):
        self._done.wait(timeout)
        return 0 if self._done.is_set() else None

    def terminate(self):
        self._stop.set()
        with self._lock:
            if self._proc is not None and self._proc.poll() is None: self._proc.terminate()

    kill = terminate


def start(text):
    """Begin speaking already-cleaned text; returns a Popen-like handle, or None when no engine exists."""
    eng, voice = engine_for(text)
    if eng == "kokoro":
        return Playback(chunks(text), lambda piece, p: kokoro_wav(piece, p, voice))
    if eng == "say":
        return subprocess.Popen(say_cmd(text, voice), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if eng == "piper":
        return Playback(chunks(text), lambda piece, p: piper_wav(piece, p, voice))
    return None


# ---------------------------------------------------------------- /tts command
def _install(dep, files, url, folder, what):
    """pip install the (pinned, reviewed) package, then download its model files — each step asks first, files are hash-checked."""
    from .deps import have, install_package  # pylint: disable=import-outside-toplevel
    if not have(dep):
        print("  " + install_package(dep))
        if not have(dep): return False
    d = model_dir(folder); d.mkdir(parents=True, exist_ok=True)
    missing = [f for f in files if not _size_ok(d / f, files[f][1]) or _sha256(d / f) != files[f][0]]
    if missing:
        mb = sum(files[f][1] for f in missing) / 1e6
        if not core.confirm(f"Download {what} (~{mb:.0f} MB, SHA-256 verified) from {url.split('/')[2]} into {d}?"):
            print("  cancelled"); return False
        for f in missing:
            print(f"  downloading {f} …", flush=True)
            try: _download_verified(url + f, d / f, *files[f])
            except Exception as e:
                print(f"  ⛔ {e}"); return False
        print("  ✓ files verified (SHA-256)")
    return True


def install_kokoro():
    return _install("kokoro_onnx", KOKORO_FILES, KOKORO_URL, "kokoro", "the Kokoro English voice model") and kokoro_ready()


def install_persian(voice=None):
    v = voice or persian_voice()
    return _install("piper", PERSIAN_VOICES[v][1], _voice_url(v), "piper", f"the Persian voice {v}") and persian_ready(v)


def _status():
    en, en_v = engine_for("hello")
    fa, fa_v = engine_for("سلام")
    print(f"English : {en or 'none'}{' · ' + en_v if en_v else ' · system voice'}")
    print(f"Persian : {(fa + ' · ' + fa_v) if persian_ready() or fa_v else 'no Persian voice (/tts install fa)'}")
    print(f"reply language: {CFG.get('reply_lang', 'auto')} (say 'speak Persian' / 'فارسی صحبت کن' / 'answer in English')  ·  "
          f"spoken replies up to ~{CFG.get('speak_max_chars')} chars")
    if en != "kokoro" and not kokoro_ready():
        print("  natural English voice: /tts install en   (local Kokoro model, ~350 MB, offline)")
        if en == "say" and not en_v and sys.platform == "darwin":
            print("  or a Premium macOS voice: System Settings → Accessibility → Spoken Content → System voice → Manage Voices… (Ava, Zoe, Evan)")
    print("  /tts install [en|fa] · /tts voices · /tts voice <name> · /tts test [text]")


def _tts_cmd(arg):
    """/tts                    show the English and Persian voices
       /tts install [en|fa]    install the natural English voice (Kokoro) and/or the Persian voice (Piper); both by default
       /tts voices             list voices
       /tts voice <name>       choose the English voice (e.g. af_heart, am_michael, bf_emma, or a macOS voice)
       /tts voice-fa <name>    choose the Persian voice: ganji_adabi (default), ganji, reza_ibrahim, amir
       /tts test [text]        hear it (Persian text is read with the Persian voice)"""
    from . import media  # pylint: disable=import-outside-toplevel
    parts = (arg or "").split(None, 1)
    sub = parts[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if sub == "install":
        which = rest.lower() or "all"
        if which in ("en", "english", "all") and install_kokoro():
            print("✅ English voice ready (kokoro · " + (CFG.get("voice") if is_kokoro_voice(CFG.get("voice")) else KOKORO_DEFAULT) + ")")
            if CFG.get("voice") and not is_kokoro_voice(CFG.get("voice")):
                print(f"  note: voice is set to macOS '{CFG['voice']}', which takes priority — /tts voice af_heart to switch")
            media.speak("Hi, I'm Alf. This is my new voice. How does it sound?", wait=True)
        if which in ("fa", "persian", "farsi", "all") and install_persian():
            print(f"✅ Persian voice ready ({persian_voice()})")
            media.speak("سلام، من الف هستم. حالا می‌توانم فارسی هم صحبت کنم.", wait=True)
        return
    if sub == "voices":
        print("English (Kokoro):" + ("" if kokoro_ready() else "  — not installed, /tts install en"))
        for n, d in KOKORO_VOICES.items(): print(f"  {n:<12} {d}")
        print("Persian (Piper, Iranian voices) — choose with /tts voice-fa <name>:")
        for n, (d, _) in PERSIAN_VOICES.items():
            mark = "●" if n == persian_voice() else " "
            print(f"  {mark} {n.split('-')[1]:<13} {d}" + ("" if persian_ready(n) else "   (downloads ~63 MB when chosen)"))
        mac = [(n, loc) for n, loc in say_voices() if loc.startswith(("en_", "fa_")) and n.split(" (")[0].lower() not in _NOVELTY]
        if mac: print("macOS voices: " + ", ".join(n for n, _ in mac))
        return
    if sub == "voice":
        if not rest: print("usage: /tts voice <name>"); return
        settings._update_setting("set", ["voice", json.dumps(rest)], "global")   # persists in ~/.alf/settings.json
        CFG["voice"] = rest
        print(f"voice: {rest} → engine {engine_for()[0]}")
        media.speak("Hi, this is how I sound now.", wait=True)
        return
    if sub in ("voice-fa", "voice_fa", "fa-voice"):
        names = {n.split("-")[1]: n for n in PERSIAN_VOICES}
        v = names.get(rest.lower(), rest if rest in PERSIAN_VOICES else "")
        if not v: print("usage: /tts voice-fa " + " | ".join(names)); return
        if not persian_ready(v) and not install_persian(v): return
        settings._update_setting("set", ["voice_fa", json.dumps(v)], "global")   # persists in ~/.alf/settings.json
        CFG["voice_fa"] = v
        print(f"Persian voice: {v}")
        media.speak("سلام، من الف هستم. این صدای جدید من است. چطور است؟", wait=True)
        return
    if sub == "test":
        media.speak(rest or "Hi, I'm Alf. I can open your browser, read your code, or just chat. What would you like to do?", wait=True)
        return
    _status()


COMMANDS["/tts"] = _tts_cmd
