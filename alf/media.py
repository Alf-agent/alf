"""Images, speech, video and GIF tools."""
import array
import base64
import contextlib
import hashlib
import inspect
import json
import math
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import wave
import zlib
from pathlib import Path
try:
    import fcntl
except ImportError:
    fcntl = None
from openai import OpenAI
from . import core, settings, tts
from .core import CFG, ROOT, as_list, confirm, safe, tool
from .deps import MissingDependency, have, need, stt_key
from .fs import write_file

# ---------------------------------------------------------------- media
def post_json(url, payload, headers=None, timeout=600):
    req = urllib.request.Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:500]}") from None

    

@tool("Generate an image from a text prompt using the configured image backend and save it as PNG.",
      prompt=("string", "Detailed English image prompt"), path=("string", "Output .png path"),
      width=("integer", "default 768", False), height=("integer", "default 768", False))
def generate_image(prompt, path, width=768, height=768):
    f = safe(path); f.parent.mkdir(parents=True, exist_ok=True); w, h = int(width), int(height)
    try:
        if CFG["image_backend"] == "openai":
            r = post_json(CFG["image_url"].rstrip("/") + "/images/generations",
                          {"model": CFG["image_model"], "prompt": prompt, "size": f"{w}x{h}", "response_format": "b64_json"},
                          {"Authorization": f"Bearer {CFG['image_key']}"})
            b64 = r["data"][0]["b64_json"]
        else:
            # r = post_json(CFG["image_url"].rstrip("/") + "/sdapi/v1/txt2img", {"prompt": prompt, "width": w, "height": h, "steps": 25})
            # b64 = r["images"][0]
            base = CFG["image_url"].rstrip("/")
            payload = {"prompt": prompt, "negative_prompt": "", "width": w, "height": h, "steps": 20, "cfg_scale": 7.5, "seed": -1}
            try:
                with urllib.request.urlopen(base + "/sdapi/v1/options", timeout=10) as o:
                    model = CFG["image_model"] or json.loads(o.read()).get("model")
            except Exception:
                model = CFG["image_model"]
            if model: payload["model"] = model
            r = post_json(base + "/sdapi/v1/txt2img", payload)
            b64 = r["images"][0]
        f.write_bytes(base64.b64decode(b64))
    except Exception as e:
        return f"ERROR: image backend '{CFG['image_backend']}' at {CFG['image_url']} failed: {e}"
    return f"created image {path}"


_VOICE_LOCK = threading.RLock()   # a one-off voice/rate is set on the shared CFG: parallel tasks must not interleave set/restore


def synth(text, f, voice=""):
    f.parent.mkdir(parents=True, exist_ok=True)
    with _VOICE_LOCK:
        prev = CFG.get("voice")
        if voice: CFG["voice"] = voice
        try: raw = tts.synth_file(tts.for_ear(clean_for_speech(text) or text, max_chars=0), f)
        finally: CFG["voice"] = prev
    if raw != f:
        if not shutil.which("ffmpeg"): return raw
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), str(f)], check=True); raw.unlink()
    return f


@tool("Convert text to speech and save an audio file (.aiff/.wav, or .m4a/.mp3 with ffmpeg). Voice names: run `say -v '?'` on macOS.",
      text=("string", "Text to speak"), path=("string", "Output audio path"), voice=("string", "Voice name, e.g. Samantha", False))
def text_to_speech(text, path, voice=""):
    try: out = synth(text, safe(path), voice)
    except Exception as e: return f"ERROR: {e}"
    return f"created audio {out.relative_to(ROOT)}"


_APPROVED_STT_MODELS = set()
_APPROVED_REMOTE_STT = set()


def _quiet_hf_progress():
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    try:
        from huggingface_hub.utils import disable_progress_bars  # pylint: disable=import-outside-toplevel
        disable_progress_bars()
    except Exception:
        pass


def _is_stt_cached(model_id, backend):
    p = Path(str(model_id)).expanduser()
    if p.exists(): return True
    repo_id = model_id if "/" in str(model_id) else (f"Systran/faster-whisper-{model_id}" if backend == "faster_whisper" else str(model_id))
    try:
        _quiet_hf_progress()
        from huggingface_hub import snapshot_download  # pylint: disable=import-outside-toplevel
        snapshot_download(repo_id, local_files_only=True)
        return True
    except ImportError:
        hf_home = Path(os.getenv("HF_HOME", Path.home() / ".cache" / "huggingface")).expanduser()
        snap_dir = hf_home / "hub" / ("models--" + repo_id.replace("/", "--")) / "snapshots"
        return snap_dir.is_dir() and any(snap_dir.iterdir())
    except Exception:
        return False


def _ensure_stt_model_permission(model_id, backend):
    if model_id in _APPROVED_STT_MODELS or _is_stt_cached(model_id, backend):
        return model_id
    if not sys.stdin.isatty():
        raise RuntimeError(
            f"STT model '{model_id}' is not cached locally and will not be downloaded without permission. "
            "Run interactively to approve downloading it or set STT_MODEL to a local model path."
        )
    print(f"\n⚠ STT model '{model_id}' ({backend}) is not cached locally.")
    print("  To run speech-to-text, Alf needs your permission to download weights from Hugging Face (audio stays local).")
    if backend == "mlx_whisper" and model_id != "mlx-community/whisper-small-mlx":
        print(f"  1) Download '{model_id}' (~1.6 GB)")
        print("  2) Download smaller 'mlx-community/whisper-small-mlx' (~500 MB)")
        print("  3) Cancel (do not download)")
        ans = input("  choose 1-3 [3]: ").strip()
        if ans == "1":
            _APPROVED_STT_MODELS.add(model_id)
            return model_id
        if ans == "2":
            chosen = "mlx-community/whisper-small-mlx"
            CFG["stt_model"] = chosen
            _APPROVED_STT_MODELS.add(chosen)
            return chosen
        raise RuntimeError("cancelled by user (STT model download was not approved)")
    if confirm(f"Download STT model '{model_id}' from Hugging Face into local cache?"):
        _APPROVED_STT_MODELS.add(model_id)
        return model_id
    raise RuntimeError("cancelled by user (STT model download was not approved)")


def ensure_stt_ready():
    """Verify STT is installed and any uncached model download is approved before listening."""
    if have("mlx_whisper"):
        m = str(CFG.get("stt_model") or os.getenv("STT_MODEL", "mlx-community/whisper-large-v3-turbo"))
        return _ensure_stt_model_permission(m, "mlx_whisper")
    if have("faster_whisper"):
        m = str(CFG.get("stt_model") or os.getenv("STT_MODEL", "small"))
        return _ensure_stt_model_permission(m, "faster_whisper")
    stt_url = str(CFG.get("stt_url") or os.getenv("STT_URL") or "").strip()
    if stt_url:
        if not settings.is_local(stt_url) and stt_url not in _APPROVED_REMOTE_STT:
            if not confirm(f"Send recorded microphone audio to remote STT server {stt_url}?"):
                raise RuntimeError("cancelled by user (remote STT not approved)")
            _APPROVED_REMOTE_STT.add(stt_url)
        return stt_url
    raise MissingDependency(stt_key())


def _transcribe_remote(p, language=""):
    stt_url = str(CFG.get("stt_url") or os.getenv("STT_URL") or "").strip()
    if not stt_url: return None
    if not settings.is_local(stt_url) and stt_url not in _APPROVED_REMOTE_STT:
        if not confirm(f"Send audio file to remote STT server {stt_url}?"):
            raise RuntimeError("cancelled by user (remote STT not approved)")
        _APPROVED_REMOTE_STT.add(stt_url)
    stt_key_val = str(CFG.get("stt_key") or os.getenv("STT_API_KEY") or "").strip()
    c = OpenAI(base_url=stt_url, api_key=stt_key_val or "none", timeout=120, max_retries=1)
    model = str(CFG.get("stt_model") or os.getenv("STT_MODEL", "whisper-1")).strip() or "whisper-1"
    with open(p, "rb") as fh:
        kw = {"model": model, "file": fh}
        if language: kw["language"] = language
        r = c.audio.transcriptions.create(**kw)
    return (getattr(r, "text", None) or "").strip()


def has_stt():
    if have("mlx_whisper") or have("faster_whisper"): return True
    return bool(str(CFG.get("stt_url") or os.getenv("STT_URL") or "").strip())


_SILENCE_HALLUCINATIONS = {
    "you", "you.", "thank you", "thank you.", "thanks", "thanks.",
    "thanks for watching", "thanks for watching.", "bye", "bye.",
    "goodbye", "goodbye.", "mbc news", "...", ".",
}
# Credits Whisper "hears" in silence/music (learned from subtitled training videos), in any language.
_CREDIT_HALLUCINATION = re.compile(
    r"субтитр|редактор|корректор|продолжение следует|amara\.org|subtitles? by|captions? by|thanks? for watching|"
    r"please subscribe|untertitel|sous-titr|altyaz|çeviri|izlediğiniz|teşekkür|subtítulos|sottotitoli|legendas|napisy|ondertitel|"
    r"ترجمه و زیرنویس|زیرنویس|請不吝|字幕|ご視聴", re.I)


def fits_language(text, lang):
    """Does the text look like it is really in `lang`? A clip forced to 'en' can still come back as Turkish or Japanese."""
    t = str(text or "")
    letters = re.findall(r"[^\W\d_]", t)
    if not letters: return False
    fa = sum(1 for c in letters if "\u0600" <= c <= "\u06FF" or "\uFB50" <= c <= "\uFEFF")
    ascii_ = sum(1 for c in letters if c.isascii())
    other = len(letters) - fa - ascii_                      # Cyrillic, CJK, Turkish ı/ş/ğ, French accents...
    if other > len(letters) // 12: return False           # "Jesu märk" (German) is not English
    if lang == "fa": return fa >= 2
    if lang == "en": return fa == 0
    return True


_LAST_STT = {"language": ""}


def _mean_logprob(segs):
    """Whisper's own confidence for a transcript (mean segment avg_logprob; about -0.1 clear .. -0.7+ guessing)."""
    vals = [float(x.get("avg_logprob")) for x in (segs or []) if isinstance(x, dict) and x.get("avg_logprob") is not None]
    return sum(vals) / len(vals) if vals else None


def _mlx_transcribe(p, repo, lang, prompt=""):
    import mlx_whisper
    need("ffmpeg")
    sig = set(inspect.signature(mlx_whisper.transcribe).parameters)
    kw = {"path_or_hf_repo": repo}
    if lang and "language" in sig: kw["language"] = lang
    if "condition_on_previous_text" in sig: kw["condition_on_previous_text"] = False
    if "no_speech_threshold" in sig: kw["no_speech_threshold"] = 0.6
    if "compression_ratio_threshold" in sig: kw["compression_ratio_threshold"] = 2.4
    if "logprob_threshold" in sig: kw["logprob_threshold"] = -1.0
    if "verbose" in sig: kw["verbose"] = None
    if prompt and "initial_prompt" in sig: kw["initial_prompt"] = prompt
    prev_pb = os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS")
    if _is_stt_cached(repo, "mlx_whisper"):
        _quiet_hf_progress()
    try:
        res = mlx_whisper.transcribe(str(p), **kw)
    finally:
        if prev_pb is None: os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)
        else: os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = prev_pb
    _LAST_STT["language"] = str((res or {}).get("language") or lang or "") if isinstance(res, dict) else lang
    segs = res.get("segments") if isinstance(res, dict) else None
    _LAST_STT["logprob"] = _mean_logprob(segs)
    if isinstance(segs, list) and segs:
        kept = [str(s.get("text", "")).strip() for s in segs if float(s.get("no_speech_prob", 0.0) or 0.0) < 0.75]
        return " ".join(x for x in kept if x).strip()
    return str((res or {}).get("text", "")).strip()


_FW_MODEL = {}


def transcribe_file(p, language="", prompt=""):
    _LAST_STT["passes"] = _LAST_STT.get("passes", 0) + 1
    lang = (language or CFG.get("stt_lang") or os.getenv("STT_LANG", "")).strip()
    if have("mlx_whisper"):
        repo = _ensure_stt_model_permission(str(CFG.get("stt_model") or os.getenv("STT_MODEL", "mlx-community/whisper-large-v3-turbo")), "mlx_whisper")
        return _mlx_transcribe(p, repo, lang, prompt)
    if have("faster_whisper"):
        from faster_whisper import WhisperModel
        m = _ensure_stt_model_permission(str(CFG.get("stt_model") or os.getenv("STT_MODEL", "small")), "faster_whisper")
        if _FW_MODEL.get("name") != m:          # load once and keep it: reloading the model on every utterance costs seconds
            _FW_MODEL.update(name=m, model=WhisperModel(m, compute_type="int8"))
        segs, info = _FW_MODEL["model"].transcribe(
            str(p), language=lang or None, vad_filter=True, condition_on_previous_text=False, no_speech_threshold=0.6, initial_prompt=prompt or None
        )
        segs = list(segs)
        text = " ".join(s.text.strip() for s in segs)
        _LAST_STT["logprob"] = _mean_logprob([{"avg_logprob": s.avg_logprob} for s in segs])
        _LAST_STT["language"] = getattr(info, "language", "") or lang
        return text
    _LAST_STT["language"] = lang
    remote = _transcribe_remote(p, lang)
    if remote is not None: return remote
    raise MissingDependency(stt_key())


@tool("Transcribe speech from an audio or video file to text (local Whisper). Optionally saves the transcript to a .txt file.",
      audio=("string", "Audio/video file path"), language=("string", "Language code such as en or fa (optional, auto-detect if empty)", False),
      save_to=("string", "Transcript output path, e.g. docs/transcript.txt (optional)", False))
def speech_to_text(audio, language="", save_to=""):
    try: text = transcribe_file(safe(audio), language)
    except MissingDependency: raise
    except Exception as e: return f"ERROR: {e}"
    if save_to: write_file(save_to, text)
    return (f"transcript saved to {save_to}\n" if save_to else "") + text[:4000]


def list_mics():
    """Return available audio input devices as [(id_or_name, label), ...]."""
    if sys.platform == "darwin":
        if not shutil.which("ffmpeg"): return []
        r = subprocess.run(["ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""], capture_output=True, text=True, check=False)
        out, in_audio = [], False
        for ln in (r.stderr or "").splitlines():
            if "AVFoundation audio devices:" in ln: in_audio = True; continue
            if in_audio:
                m = re.search(r"\[(\d+)\]\s+(.+)$", ln)
                if m: out.append((m.group(1), m.group(2).strip()))
        return out
    return []


def default_mic():
    """Pick configured or first physical microphone (skipping loopback drivers)."""
    dev = str(CFG.get("mic_device") or os.getenv("MIC_DEVICE", "")).strip()
    if dev: return dev
    if sys.platform == "darwin":
        mics = list_mics()
        for idx, label in mics:
            if not re.search(r"teams audio|blackhole|soundflower|loopback|virtual|obs", label, re.I):
                return f":{idx}"
        return f":{mics[0][0]}" if mics else ":0"
    return "default"


def _mic_src_args():
    dev = default_mic()
    if sys.platform == "darwin":
        if ":" not in dev: dev = ":" + dev
        return ["-f", "avfoundation", "-i", dev]
    if sys.platform.startswith("linux"):
        return ["-f", "pulse", "-i", dev or "default"]
    return ["-f", "dshow", "-i", f"audio={dev}" if dev and dev != "default" else "audio=default"]


def _mic_error(stderr):
    hint = " (allow Microphone access for your terminal in System Settings > Privacy & Security > Microphone; list devices: ffmpeg -f avfoundation -list_devices true -i '')" if sys.platform == "darwin" else ""
    return f"recording failed{hint}: {(stderr or '')[-300:]}"


CFG.setdefault("voice_silence_sec", "0.8")   # pause that ends an utterance (0.6-1.2 s is typical for voice assistants)
CFG.setdefault("voice_max_seconds", 15)       # hard cap for one utterance once speech has started
CFG.setdefault("vad", "auto")                 # auto (webrtcvad if installed, else energy) | webrtc | energy
settings.SCALARS.update({"voice_silence_sec": "str", "voice_max_seconds": "int", "vad": "str"})

_FRAME_MS = 30
_FRAME_BYTES = 16000 * 2 * _FRAME_MS // 1000      # 960 bytes = 30 ms of 16 kHz mono s16le (a frame size webrtcvad accepts)


def voice_silence_sec(default=0.8):
    try: return min(max(float(CFG.get("voice_silence_sec") or default), 0.3), 4.0)
    except (TypeError, ValueError): return default


class _RawVad:   # pylint: disable=too-few-public-methods
    """The WebRTC VAD straight from its compiled module. webrtcvad.py itself imports pkg_resources, which newer
    setuptools no longer ship, so `import webrtcvad` fails even though the detector is installed and works."""
    def __init__(self, mode=2):
        import _webrtcvad  # pylint: disable=import-outside-toplevel,import-error
        self._m = _webrtcvad
        self._vad = _webrtcvad.create(); _webrtcvad.init(self._vad); _webrtcvad.set_mode(self._vad, mode)

    def is_speech(self, buf, sample_rate, length=None):
        return self._m.process(self._vad, sample_rate, buf, length or len(buf) // 2)


_VAD_CACHE = {}


def _webrtc_vad():
    if str(CFG.get("vad", "auto")).lower() == "energy": return None
    try:
        import webrtcvad  # pylint: disable=import-outside-toplevel
        return webrtcvad.Vad(2)
    except Exception:
        pass
    try:
        return _RawVad(2)
    except Exception:
        return None


class Endpointer:  # pylint: disable=too-many-instance-attributes
    """Decides, frame by frame, when an utterance starts and when it is FINISHED.

    Best practices used by voice assistants:
    - calibrate the noise floor first and keep tracking it (fast down, slow up), also after speech started
    - hysteresis: a higher threshold to START speech than to CONTINUE it, plus a level relative to the speaker's own loudness
    - speech starts only after several voiced frames (a click or a cough onset is not speech)
    - an utterance ends after a short trailing pause (endpointing); short commands end sooner, long dictation tolerates thinking pauses
    - a lone voiced frame inside the pause does not restart it
    - optional WebRTC VAD as a second opinion, so steady noise (fans, hum) is not taken for speech
    """
    SKIP, CALIB = 5, 10            # frames: mic-open transient (150 ms), noise calibration (300 ms)

    def __init__(self, silence_sec=0.8, max_speech_sec=15.0, start_timeout_sec=8.0, vad=None, ambient=None):
        self.silence_sec, self.max_speech_sec, self.start_timeout_sec, self.vad = silence_sec, max_speech_sec, start_timeout_sec, vad
        self.ambient = ambient          # room level learned by earlier listens: talking right as the mic opens must not become "the noise floor"
        self.n, self.noise, self.calib, self.level = 0, 45.0, [], 0.0
        self.recent, self.started, self.start_frame, self.voiced_frames = [], False, 0, 0
        self.trailing, self.run, self.done, self.reason = 0, 0, False, ""
        self.peak, self.window = 0.0, []   # speaker's loudness (slow decay) and the last 0.45 s of frame levels

    def _voiced(self, rms, raw):
        start_t = max(60.0, min(self.noise * 2.6, 900.0))
        cont_t = max(45.0, min(self.noise * 1.7, 700.0), self.level * 0.12, self.peak * 0.22)   # quieter than ~1/5 of your voice = pause
        energy = rms > (cont_t if self.started else start_t)
        if not energy or self.vad is None or len(raw) != _FRAME_BYTES: return energy
        try: speech = self.vad.is_speech(raw, 16000)
        except Exception: return energy
        return speech or rms > start_t * 2.5      # loud and clearly above the floor counts even if the VAD hesitates

    def _steady(self):
        """Background sound that stays flat (fan, hum, TV bed) after you stop. Speech rises and falls with every syllable."""
        w = self.window
        if len(w) < 15 or not self.peak: return False
        mean = sum(w) / len(w)
        if mean >= self.peak * 0.6: return False
        sd = math.sqrt(sum((x - mean) ** 2 for x in w) / len(w))
        return sd / max(mean, 1.0) < 0.18

    def endpoint_sec(self):
        dur = self.voiced_frames * _FRAME_MS / 1000
        if dur < 1.2: return self.silence_sec * 0.85      # "open chrome": answer quickly
        if dur < 6.0: return self.silence_sec
        return self.silence_sec * 1.3                     # long dictation: allow thinking pauses

    def feed(self, raw):
        """Feed one 30 ms frame. Returns True when the utterance is finished (see .reason)."""
        self.n += 1
        samples = array.array("h"); samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
        if not samples or self.n <= self.SKIP: return False
        rms = math.sqrt(sum(x * x for x in samples) / len(samples))
        if len(self.calib) < self.CALIB and not self.started:
            self.calib.append(rms); self.noise = max(15.0, sorted(self.calib)[len(self.calib) // 2])
            if self.ambient: self.noise = min(self.noise, max(15.0, self.ambient * 1.5))
            return False
        voiced = self._voiced(rms, raw)
        if self.started:
            self.window = (self.window + [rms])[-15:]
            if voiced and self._steady():
                voiced = False
                self.noise = max(self.noise, min(sum(self.window) / len(self.window), 700.0))   # learn the new background level
        if not voiced:
            self.noise = max(15.0, 0.9 * self.noise + 0.1 * rms if rms < self.noise else 0.995 * self.noise + 0.005 * rms)
        self.recent = (self.recent + [voiced])[-6:]
        if not self.started:
            if sum(self.recent) >= 4:                       # >= 120 ms of speech in the last 180 ms
                self.started, self.start_frame, self.voiced_frames = True, self.n - len(self.recent), sum(self.recent)
                self.level = rms
            elif (self.n - self.SKIP) * _FRAME_MS / 1000 >= self.start_timeout_sec:
                self.done, self.reason = True, "no speech"
            return self.done
        self.run = self.run + 1 if voiced else 0
        if voiced:
            self.voiced_frames += 1; self.level = 0.9 * self.level + 0.1 * rms if self.level else rms
            self.peak = max(self.peak * 0.998, rms)
            if self.run >= 2: self.trailing = 0             # real speech again (not a single click)
            else: self.trailing += 1
        else:
            self.trailing += 1
        if self.trailing * _FRAME_MS / 1000 >= self.endpoint_sec():
            self.done, self.reason = True, "end of speech"
        elif (self.n - self.start_frame) * _FRAME_MS / 1000 >= self.max_speech_sec:
            self.done, self.reason = True, "max length"
        return self.done

    def trim(self, frames):
        """Keep 300 ms before speech started and 250 ms after it ended: shorter audio = faster, cleaner transcription."""
        first = max(self.start_frame - 10, 0)
        last = len(frames) - max(self.trailing - 8, 0) if self.done and self.reason == "end of speech" else len(frames)
        return frames[first:max(last, first + 1)]


_AMBIENT = {}      # the room's background level, remembered between listens
_LAST_REC = {}     # how the last recording ended (for the timing line in ~/.alf/voice.log)


def _record_vad(out, src_args, silence_sec=None, max_seconds=None, start_timeout_sec=8, quiet=False, stdin_stop=True, stop_event=None):
    """Record 16 kHz mono until the speaker has FINISHED (short trailing pause), Enter, or the length cap. Returns False if nobody spoke."""
    silence_sec = voice_silence_sec() if silence_sec is None else float(silence_sec)
    max_seconds = float(max_seconds or CFG.get("voice_max_seconds") or 15)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *src_args, "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    ep = Endpointer(silence_sec=silence_sec, max_speech_sec=max_seconds, start_timeout_sec=start_timeout_sec, vad=_webrtc_vad(),
                    ambient=_AMBIENT.get("noise"))
    t0 = time.time()
    frames, is_tty, shown = [], stdin_stop and sys.stdin.isatty(), False
    if not quiet:
        print(f"🎙️  listening… speak naturally; I stop when you pause (~{silence_sec:g}s) or when you press Enter")
    hard_cap = int((start_timeout_sec + max_seconds + 2) * 1000 / _FRAME_MS)
    try:
        for _ in range(hard_cap):
            if stop_event is not None and stop_event.is_set(): break
            raw = proc.stdout.read(_FRAME_BYTES)
            if not raw: break
            frames.append(raw)
            if ep.feed(raw): break
            if ep.started and not shown and not quiet:
                print("   ● hearing you…", flush=True); shown = True
            if is_tty and len(frames) % 3 == 0:
                try:
                    if select.select([sys.stdin], [], [], 0)[0]:
                        sys.stdin.readline(); ep.reason = "enter"; break
                except Exception: pass
    finally:
        proc.terminate()
        try: _, err = proc.communicate(timeout=3)
        except Exception:
            proc.kill(); _, err = proc.communicate()
        _SPOKE["until"] = max(_SPOKE.get("until", 0.0), time.time() + 1.5)   # macOS keeps reporting the mic as running briefly
    if not frames:
        raise RuntimeError(_mic_error(err.decode("utf-8", "replace") if isinstance(err, bytes) else err))
    if ep.reason in ("no speech", "end of speech") and ep.calib:
        _AMBIENT["noise"] = ep.noise if not _AMBIENT.get("noise") else 0.7 * _AMBIENT["noise"] + 0.3 * ep.noise
    _LAST_REC.update(secs=round(time.time() - t0, 1), reason=ep.reason or "stopped",
                     speech=round(ep.voiced_frames * _FRAME_MS / 1000, 1))
    if not ep.started:
        return False
    if not quiet and ep.reason == "max length":
        print(f"   (stopped at the {max_seconds:g}s limit)")
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(b"".join(ep.trim(frames)))
    return True


def _analyze_samples(samples, rate=16000):
    if len(samples) < 400:
        return {"peak": 0, "active_pct": 0, "tone": ""}
    chunk = max(rate // 10, 1)
    rms_vals = []
    for i in range(0, len(samples), chunk):
        seg = samples[i:i + chunk]
        if seg: rms_vals.append(math.sqrt(sum(s * s for s in seg) / len(seg)))
    sorted_rms = sorted(rms_vals)
    noise_floor = max(15.0, sorted_rms[0])
    thresh = max(65.0, min(noise_floor * 2.2, 220.0))
    active = [r for r in rms_vals if r > thresh]
    active_pct = int(100 * len(active) / max(len(rms_vals), 1))
    pool = active or rms_vals
    mean_rms = sum(pool) / len(pool)
    var = sum((r - mean_rms) ** 2 for r in pool) / len(pool)
    cv = math.sqrt(var) / max(mean_rms, 1.0)
    zcr = sum(1 for a, b in zip(samples, samples[1:]) if (a >= 0) != (b >= 0)) / max(len(samples) - 1, 1)
    energy = "soft/low energy" if mean_rms < 250 else ("loud/emphatic energy" if mean_rms > 1800 else "moderate energy")
    delivery = "expressive/animated" if (cv > 0.55 or zcr > 0.14) else ("calm/steady" if cv < 0.35 else "natural")
    dur = len(samples) / rate
    peak = max(abs(s) for s in samples)
    return {
        "peak": peak,
        "active_pct": active_pct,
        "tone": f"duration={dur:.1f}s, energy={energy}, delivery={delivery}, active_speech={active_pct}%",
    }


def _analyze_voice_cues(wav_path):
    """Extract lightweight acoustic prosody/emotion cues from a 16kHz mono WAV using stdlib only."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate() or 16000
            raw = wf.readframes(wf.getnframes())
    except Exception:
        return ""
    samples = array.array("h"); samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
    return _analyze_samples(samples, rate)["tone"]


def _prepare_audio_for_stt(wav_path):
    """Analyze raw mic audio, reject pure silence/noise, and normalize quiet speech before STT."""
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate() or 16000
        raw = wf.readframes(wf.getnframes())
    samples = array.array("h"); samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
    stats = _analyze_samples(samples, rate)
    peak = stats["peak"]
    if peak < 160 or (stats["active_pct"] < 4 and peak < 400):
        return False, stats
    if 0 < peak < 18000:
        gain = min(24.0, 20000.0 / peak)
        if gain > 1.25:
            norm = array.array("h", (max(-32767, min(32767, int(s * gain))) for s in samples))
            with wave.open(str(wav_path), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(rate); wf.writeframes(norm.tobytes())
    return True, stats


def _flush_stdin():
    if not sys.stdin.isatty(): return
    try:
        import termios  # pylint: disable=import-outside-toplevel
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except Exception:
        pass


def _stop_proc_and_join(proc, reader):
    """Terminate ffmpeg and wait for the process + reader thread BEFORE closing pipes (avoids CPython BufferedReader race)."""
    try:
        if proc.poll() is None:
            proc.terminate()
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
    except Exception:
        pass
    reader.join(timeout=2)
    err = ""
    try:
        if proc.stderr is not None:
            raw_err = proc.stderr.read()
            err = raw_err.decode("utf-8", "replace") if isinstance(raw_err, bytes) else str(raw_err or "")
    except Exception:
        pass
    for stream in (proc.stdout, proc.stderr):
        try:
            if stream is not None: stream.close()
        except Exception:
            pass
    return err


def _record_until_enter(out, src_args):
    """Record 16kHz mono PCM until the user presses Enter (manual stop on user demand)."""
    if not sys.stdin.isatty():
        return _record_vad(out, src_args)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *src_args, "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"]
    last_err = ""
    for attempt in range(2):
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        chunks = []
        ready = threading.Event()
        stop_ev = threading.Event()

        def _reader(p=proc, ch=chunks, ev=ready, sev=stop_ev):
            try:
                while not sev.is_set():
                    data = p.stdout.read(3200)
                    if not data:
                        break
                    ch.append(data)
                    ev.set()
            except (ValueError, OSError):
                pass
            finally:
                ev.set()

        reader = threading.Thread(target=_reader, daemon=True)
        reader.start()
        ready.wait(timeout=4.0)
        if not chunks:
            stop_ev.set()
            last_err = _stop_proc_and_join(proc, reader)
            if attempt == 0:
                time.sleep(0.35)
                continue
            raise RuntimeError(_mic_error(last_err))
        _flush_stdin()
        try:
            input("🎙️  Listening... speak as long as you need, then press [Enter] when finished (Ctrl+C cancels): ")
        finally:
            stop_ev.set()
            _stop_proc_and_join(proc, reader)
        with wave.open(str(out), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(b"".join(chunks))
        return True
    raise RuntimeError(_mic_error(last_err))


_MACOS_MIC_BUSY_SWIFT = r"""
import CoreAudio
import Foundation

var deviceID = AudioDeviceID(0)
var size = UInt32(MemoryLayout<AudioDeviceID>.size)
var addr = AudioObjectPropertyAddress(
    mSelector: kAudioHardwarePropertyDefaultInputDevice,
    mScope: kAudioObjectPropertyScopeGlobal,
    mElement: kAudioObjectPropertyElementMain
)
if AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &addr, 0, nil, &size, &deviceID) == noErr && deviceID != kAudioObjectUnknown {
    var running: UInt32 = 0
    var runSize = UInt32(MemoryLayout<UInt32>.size)
    var runAddr = AudioObjectPropertyAddress(
        mSelector: kAudioDevicePropertyDeviceIsRunningSomewhere,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    if AudioObjectGetPropertyData(deviceID, &runAddr, 0, nil, &runSize, &running) == noErr {
        print(running != 0 ? "BUSY" : "IDLE")
        exit(0)
    }
}
print("UNKNOWN")
"""

_MIC_THREAD_LOCK = threading.Lock()
_CAPTURING = False


def _ensure_mic_busy_bin():
    try: return core.build_swift_helper(_MACOS_MIC_BUSY_SWIFT, "alf_mic_busy", settings.global_dir() / "bin")
    except RuntimeError: return None


_SPOKE = {"until": 0.0}


def is_mic_busy_by_other():
    """Return True if another process/app (e.g. Zoom/Teams/another Alf) currently holds the microphone.
    Alf's own speech is not "another app": while it talks (and for a moment after) the check is skipped, because with a
    headset (AirPods etc.) playing audio makes macOS report the headset's microphone as running."""
    if is_speaking():
        _SPOKE["until"] = time.time() + 1.5
        return False
    if _CAPTURING:
        return True
    if fcntl is not None:
        lock_file = settings.global_dir() / "mic.lock"
        lock_file.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(lock_file, "a+", encoding="utf-8") as fh:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except BlockingIOError:
                    return True
        except Exception:
            pass
    if sys.platform == "darwin" and shutil.which("swiftc") and time.time() > _SPOKE["until"]:
        try:
            exe = _ensure_mic_busy_bin()
            if exe:
                r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=2, check=False)
                if r.returncode == 0 and "BUSY" in (r.stdout or ""):
                    return True
        except Exception:
            pass
    return False


@contextlib.contextmanager
def mic_lock(blocking=True):
    """Cross-thread + cross-process microphone lock so Alf commands and service never collide."""
    global _CAPTURING  # pylint: disable=global-statement
    acquired = _MIC_THREAD_LOCK.acquire(blocking=blocking)
    if not acquired:
        raise BlockingIOError("microphone is busy")
    fh = None
    try:
        if fcntl is not None:
            lf = settings.global_dir() / "mic.lock"
            lf.parent.mkdir(parents=True, exist_ok=True)
            fh = open(lf, "a+", encoding="utf-8")
            flags = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.flock(fh.fileno(), flags)
        _CAPTURING = True
        yield
    finally:
        _CAPTURING = False
        if fh is not None:
            try: fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
            except Exception: pass
            try: fh.close()
            except Exception: pass
        _MIC_THREAD_LOCK.release()


def is_hallucination(text):
    """Whisper output that is not real speech: empty, filler, looping phrases, or text that is mostly repetition."""
    t = " ".join(str(text or "").split()).strip()
    low = t.lower()
    if not t or low in _SILENCE_HALLUCINATIONS or not re.search(r"\w", t) or _CREDIT_HALLUCINATION.search(t): return True
    words = re.findall(r"\w+", low)
    if len(words) >= 8:
        grams = [" ".join(words[i:i + 3]) for i in range(len(words) - 2)]
        if grams and max(grams.count(g) for g in set(grams)) >= 3: return True          # "the old body that is new" x20
        if len(t) > 40 and len(t) / max(len(zlib.compress(t.encode("utf-8"))), 1) > 2.4: return True
    return False


CFG.setdefault("stt_retry_logprob", -0.4)   # below this confidence, try your other languages and keep the most confident
CFG.setdefault("stt_min_logprob", -1.0)     # below this, Whisper is guessing: treat as background sound


def _transcribe_best(out, language, hint, languages, accept):
    """Transcribe, and when Whisper is unsure which of your languages you spoke, decide by its own confidence.
    Short clips with an accent are often decoded in the wrong language: Persian 'کروم رو باز کن' comes out as English
    'Chrome Robosco' with low confidence. Then every language you speak is tried and the most confident accepted text wins.
    Returns (text, language, accepted)."""
    _LAST_STT["logprob"] = None
    text = transcribe_file(out, language, hint)
    lang, lp = _LAST_STT.get("language", ""), _LAST_STT.get("logprob")
    good = "" if is_hallucination(text) or (languages and not language and not fits_language(text, lang)) else text
    sure = lp is None or lp >= float(CFG.get("stt_retry_logprob", -0.4))
    in_langs = language or not languages or lang in languages
    if good and (accept is None or accept(good)) and in_langs and (sure or len(languages or []) < 2):
        return good, lang, True
    if language or not languages:
        return good, lang, accept is None and bool(good)
    if accept is not None and good and len(good.split()) > 6 and fits_language(good, lang):
        return good, lang, False                   # a long sentence in a clear language without the name: chatter, no extra passes
    cands = []                                     # (accepted, confidence, text, language)
    if good: cands.append((accept is None or accept(good), lp if lp is not None else 0.0, good, lang))
    for alt in languages:
        if alt == lang and good: continue
        _LAST_STT["logprob"] = None
        t = transcribe_file(out, alt, hint)
        if is_hallucination(t) or not fits_language(t, alt): continue
        alp = _LAST_STT.get("logprob")
        cands.append((accept is None or accept(t), alp if alp is not None else 0.0, t, alt))
    floor = float(CFG.get("stt_min_logprob", -1.0))
    in_yours = [c for c in cands if c[3] in languages and c[1] >= floor]   # only text in a language you speak, said clearly enough
    if not in_yours: return "", lang, False
    best = max(in_yours, key=lambda c: (c[0], c[1]))
    return best[2], best[3], bool(best[0]) and (accept is not None or bool(best[2]))


def record_utterance(silence_sec=None, max_seconds=None, start_timeout_sec=15, stop_event=None):
    """Record ONE utterance (until the speaker pauses) into a private temp file and return its path, or None if nobody spoke.
    The caller transcribes it later with transcribe_utterance() and deletes it with discard_utterance()."""
    need("ffmpeg")
    tmpdir = Path(tempfile.mkdtemp(prefix="alf_ear_"))
    out = tmpdir / "utt.wav"
    try:
        with mic_lock(blocking=True):
            ok = _record_vad(out, _mic_src_args(), silence_sec=silence_sec, max_seconds=max_seconds, start_timeout_sec=start_timeout_sec,
                             quiet=True, stdin_stop=False, stop_event=stop_event)
    except BaseException:
        shutil.rmtree(tmpdir, ignore_errors=True); raise
    if not ok:
        shutil.rmtree(tmpdir, ignore_errors=True); return None
    return out


def discard_utterance(path):
    if path: shutil.rmtree(Path(path).parent, ignore_errors=True)


def transcribe_utterance(path, language="", hint="", languages=None, accept=None):
    """Turn a recorded utterance into {'text', 'tone', 'language'[, 'ignored']} (same shape as listen_with_cues)."""
    ok, stats = _prepare_audio_for_stt(path)
    if not ok: return {"text": "", "tone": ""}
    lang = language or CFG.get("stt_lang") or os.getenv("STT_LANG", "")
    t_stt = time.time(); _LAST_STT["passes"] = 0
    with stt_running():
        text, detected, ok = _transcribe_best(path, lang, hint, [x for x in (languages or []) if x], accept)
    _LAST_REC.update(stt=round(time.time() - t_stt, 1), passes=_LAST_STT.get("passes", 0))
    if not text or (languages and not lang and detected not in languages):
        return {"text": "", "tone": "", "ignored": "background sound (no clear speech)"}
    if accept is not None and not ok: return {"text": text, "tone": "", "language": detected, "ignored": "no wake word"}
    return {"text": text, "tone": stats["tone"], "language": detected}


@contextlib.contextmanager
def stt_running():
    """While speech is being transcribed, new model calls wait a moment (see models): Whisper and the LLM share the GPU,
    and a starved Whisper is why hearing 'Alfi' could take a minute while a request was being worked on."""
    with core.STT_LOCK: core.STT_ACTIVE[0] += 1
    try: yield
    finally:
        with core.STT_LOCK: core.STT_ACTIVE[0] -= 1


def listen_with_cues(*args, **kwargs):
    """Record speech from the microphone and return {'text': str, 'tone': str}.
    auto_stop=True: stops by itself when the speaker pauses (end-of-speech detection; Enter also stops).
    seconds>0: fixed length.  Otherwise (auto_stop=False) records until the user presses Enter.
    The recording lives in a private temporary folder and is deleted right after transcription."""
    tmpdir = tempfile.mkdtemp(prefix="alf_listen_")          # 0700, unique: no shared /tmp file, no recordings left behind
    try: return _listen_with_cues(Path(tmpdir) / "listen.wav", *args, **kwargs)
    finally: shutil.rmtree(tmpdir, ignore_errors=True)


def _listen_with_cues(out, seconds=0, silence_sec=None, max_seconds=None, language="", auto_stop=False, on_recorded=None, quiet=False,
                      start_timeout_sec=8, stdin_stop=True, stop_event=None, hint="", languages=None, accept=None):
    need("ffmpeg")
    src_args = _mic_src_args()
    secs = float(seconds or 0)
    with mic_lock(blocking=True):
        if secs > 0:
            if not quiet: print(f"🎙️  recording {secs:g}s... speak now")
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *src_args, "-t", str(secs), "-ar", "16000", "-ac", "1", str(out)],
                               capture_output=True, text=True, check=False)
            if r.returncode != 0: raise RuntimeError(_mic_error(r.stderr))
        elif auto_stop:
            if not _record_vad(out, src_args, silence_sec=silence_sec, max_seconds=max_seconds, start_timeout_sec=start_timeout_sec, quiet=quiet, stdin_stop=stdin_stop, stop_event=stop_event):
                if on_recorded: on_recorded()
                return {"text": "", "tone": ""}
        else:
            if not _record_until_enter(out, src_args):
                if on_recorded: on_recorded()
                return {"text": "", "tone": ""}
    if on_recorded: on_recorded()
    return transcribe_utterance(out, language, hint, languages, accept)


def listen(seconds=0, silence_sec=None, max_seconds=None, language="", auto_stop=False, on_recorded=None, quiet=False, start_timeout_sec=8, stdin_stop=True, stop_event=None):
    return listen_with_cues(seconds=seconds, silence_sec=silence_sec, max_seconds=max_seconds, language=language, auto_stop=auto_stop, on_recorded=on_recorded, quiet=quiet, start_timeout_sec=start_timeout_sec, stdin_stop=stdin_stop, stop_event=stop_event)["text"]


_SPEAK_LOCK = threading.Lock()
_SPEAK_PROC = None
SPEECH_STARTED = threading.Event()   # set whenever Alf starts talking: a listen that is running must drop what it recorded
_SPOKEN = []                         # (time, words) of recent speech, to recognise Alf's own voice coming back through the mic


def _words(text):
    return re.findall(r"[\w\u0600-\u06ff]+", str(text or "").lower())


def is_own_echo(text, window=90.0):
    """True if the transcript is mostly words Alf itself said in the last `window` seconds."""
    heard = _words(text)
    if len(heard) < 2: return False
    now = time.time()
    for t, said in list(_SPOKEN):
        if now - t > window: continue
        hits = sum(1 for w in heard if w in said)
        if hits / len(heard) >= 0.7: return True
    return False


def is_speaking():
    with _SPEAK_LOCK:
        proc = _SPEAK_PROC
    return proc is not None and proc.poll() is None


def clean_for_speech(text):
    """Strip emojis, file lists, code fences, and markdown syntax so TTS reads cleanly."""
    t = str(text or "").strip()
    if not t: return ""
    t = re.sub(r"^[✅⛔❌⚠️🎙️●]+\s*", "", t)
    t = re.sub(r"\n+Files:\s*.*$", "", t, flags=re.S)
    had_code = bool(re.search(r"```.*?```", t, flags=re.S))
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)
    t = re.sub(r"[`*_~#>|]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if not t and had_code: return "Done. I wrote the code."
    return t


def stop_speaking():
    global _SPEAK_PROC  # pylint: disable=global-statement
    with _SPEAK_LOCK:
        proc = _SPEAK_PROC
        _SPEAK_PROC = None
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=2)
        except Exception: proc.kill()


def wait_speaking():
    with _SPEAK_LOCK:
        proc = _SPEAK_PROC
    if proc is not None and proc.poll() is None:
        proc.wait()


def speak(text, wait=False, voice="", rate=0, max_chars=None):
    """Say text aloud with the most natural engine available (see alf/tts.py); stops anything already speaking."""
    global _SPEAK_PROC  # pylint: disable=global-statement
    clean = tts.for_ear(clean_for_speech(text), max_chars=max_chars)[:4000]
    if not clean: return
    stop_speaking()
    with _VOICE_LOCK:
        saved = {k: CFG.get(k) for k in ("voice", "speech_rate")}
        if voice: CFG["voice"] = voice
        if rate: CFG["speech_rate"] = rate
        try: proc = tts.start(clean)
        except Exception: proc = None
        finally: CFG.update(saved)
    if proc is None: return
    _SPOKEN.append((time.time(), set(_words(clean))))
    del _SPOKEN[:-8]
    SPEECH_STARTED.set()
    with _SPEAK_LOCK:
        _SPEAK_PROC = proc
    if wait:
        proc.wait()
        with _SPEAK_LOCK:
            if _SPEAK_PROC is proc: _SPEAK_PROC = None


@tool("Record speech from the microphone and transcribe it to text along with vocal tone cues.",
      seconds=("integer", "Recording duration in seconds (0 = auto-stop on silence, default 0)", False),
      language=("string", "Optional language code such as en or fa", False))
def listen_voice(seconds=0, language=""):
    try:
        res = listen_with_cues(seconds=int(seconds or 0), language=language, auto_stop=True)   # the tool never waits for Enter
        if not res["text"]: return "(no speech detected)"
        return f"{res['text']}\n[voice tone: {res['tone']}]" if res["tone"] else res["text"]
    except MissingDependency:
        raise
    except Exception as e:
        return f"ERROR: {e}"


@tool("Speak a short response aloud to the user using text-to-speech.",
      text=("string", "Plain text to speak aloud"),
      voice=("string", "Optional voice name", False))
def speak_aloud(text, voice=""):
    try:
        if tts.engine_for(text)[0] is None:
            return "ERROR: no TTS engine found (run /tts install, or use macOS 'say' or piper with PIPER_MODEL)"
        speak(text, wait=True, voice=voice, max_chars=0)
        return "spoke aloud"
    except Exception as e:
        return f"ERROR: {e}"


@tool("Build an MP4 slideshow video from images, optionally with an audio track. Requires ffmpeg.",
      images=("array", "Image paths in order"), path=("string", "Output .mp4 path"),
      seconds_per_image=("integer", "default 4", False), audio=("string", "Optional audio file path", False))
def make_video(images, path, seconds_per_image=4, audio=""):
    need("ffmpeg")
    imgs = [safe(p) for p in as_list(images)]
    if not imgs: return "ERROR: no images"
    out = safe(path); out.parent.mkdir(parents=True, exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="alf_video_")
    lst = Path(tmpdir) / "list.txt"                 # never next to the video: summary.mp4 must not clobber summary.txt
    lines = []
    for p in imgs: lines += [f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'", f"duration {int(seconds_per_image)}"]
    lines.append(lines[-2]); lst.write_text("\n".join(lines))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
    if audio: cmd += ["-i", str(safe(audio))]
    cmd += ["-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            "-r", "30", "-c:v", "libx264"] + (["-c:a", "aac", "-shortest"] if audio else []) + [str(out)]
    try: r = subprocess.run(cmd, capture_output=True, text=True)
    finally: shutil.rmtree(tmpdir, ignore_errors=True)
    return f"created video {path}" if r.returncode == 0 else f"ERROR: ffmpeg: {r.stderr[-800:]}"


def _audio_secs(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)], capture_output=True, text=True)
    return float(r.stdout.strip())


_MOTION = [  # (zoom expr, x expr, y expr) -- Ken Burns style camera moves, cycled per scene
    ("min(zoom+{s},1.3)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),                       # slow zoom in
    ("if(eq(on,0),1.3,max(zoom-{s},1.0))", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),      # slow zoom out
    ("1.25", "(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"),                                 # pan left to right
    ("1.25", "(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"),                             # pan right to left
]


@tool("Build a narrated MP4 with real camera motion (zoom/pan): image i is shown for exactly the duration of audio i, then all parts are joined in order. Requires ffmpeg.",
      images=("array", "Image paths in order"), audios=("array", "Audio paths, same count and order as images"),
      path=("string", "Output .mp4 path"))
def make_narrated_video(images, audios, path):
    need("ffmpeg")
    if not shutil.which("ffprobe"): return "ERROR: ffprobe not found (it ships with ffmpeg). Ask the user to run: brew reinstall ffmpeg"
    imgs, auds = [safe(p) for p in as_list(images)], [safe(p) for p in as_list(audios)]
    if not imgs or len(imgs) != len(auds):
        return f"ERROR: need the same number of images and audios (got {len(imgs)} images, {len(auds)} audios)"
    for p in imgs + auds:
        if not p.is_file(): return f"ERROR: file not found: {p.relative_to(ROOT)}"
    out = safe(path); out.parent.mkdir(parents=True, exist_ok=True)
    fps, W, H = 30, 1280, 720
    with tempfile.TemporaryDirectory() as td:
        parts = []
        for i, (im, au) in enumerate(zip(imgs, auds)):
            try: n = max(int(_audio_secs(au) * fps) + 1, 2)
            except Exception as e: return f"ERROR: cannot read duration of {au.name}: {e}"
            z, x, y = _MOTION[i % len(_MOTION)]
            z, x, y = (e.format(s=round(0.3 / n, 6), n=n) for e in (z, x, y))
            vf = (f"scale={W * 2}:{H * 2}:force_original_aspect_ratio=decrease,pad={W * 2}:{H * 2}:(ow-iw)/2:(oh-ih)/2,setsar=1,"
                  f"zoompan=z='{z}':x='{x}':y='{y}':d={n}:s={W}x{H}:fps={fps},format=yuv420p")
            part = Path(td) / f"part{i}.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(im), "-i", str(au), "-vf", vf,
                                "-c:v", "libx264", "-c:a", "aac", "-ar", "44100", "-ac", "2", "-shortest", str(part)],
                               capture_output=True, text=True)
            if r.returncode != 0: return f"ERROR: ffmpeg failed on part {i + 1}: {r.stderr[-600:]}"
            parts.append(part)
        lst = Path(td) / "list.txt"; lst.write_text("\n".join(f"file '{p}'" for p in parts))
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(out)],
                           capture_output=True, text=True)
    return f"created video {path} (zoom/pan motion, {len(parts)} scenes)" if r.returncode == 0 else f"ERROR: ffmpeg concat: {r.stderr[-600:]}"


def _num(v, default):
    try: return float(v)
    except Exception: return default


def _flag(v, default):
    if v is None or str(v).strip() == "": return default
    return str(v).strip().lower() in ("1", "true", "yes", "y", "on")


# motion presets: positions are fractions of the canvas (0..1); hop = jump height (fraction of canvas height),
# cycles = hops/steps per loop, drift = smooth vertical float amplitude, sway = tilt in degrees, pulse = scale pulse
_GIF_MOTIONS = {
    "walk":   dict(start=(0.12, 0.74), end=(0.88, 0.74), hop=0.03, cycles=6, sway=4),
    "run":    dict(start=(0.10, 0.74), end=(0.90, 0.74), hop=0.06, cycles=8, sway=7),
    "fly":    dict(start=(0.10, 0.30), end=(0.90, 0.30), drift=0.04, cycles=1, sway=6),
    "bounce": dict(start=(0.50, 0.74), end=(0.50, 0.74), hop=0.22, cycles=2),
    "float":  dict(start=(0.50, 0.55), end=(0.50, 0.55), drift=0.04, cycles=1, sway=3),
    "pulse":  dict(start=(0.50, 0.60), end=(0.50, 0.60), pulse=0.15),
    "orbit":  dict(start=(0.50, 0.55), end=(0.50, 0.55), orbit=0.28, sway=0),
    "wave":   dict(start=(0.50, 0.70), end=(0.50, 0.70), sway=14, cycles=2),
}


def _cut_background(img, tol=48):
    """Make a solid-colour background transparent (flood fill from the 4 corners). Returns RGBA."""
    from PIL import Image, ImageDraw, ImageFilter
    img = img.convert("RGBA")
    if img.getchannel("A").getextrema()[0] < 250: return img
    work = img.copy(); w, h = work.size
    for xy in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        ImageDraw.floodfill(work, xy, (0, 0, 0, 0), thresh=tol)
    alpha = work.getchannel("A").filter(ImageFilter.MinFilter(3)).filter(ImageFilter.GaussianBlur(0.6))
    img.putalpha(alpha)
    return img


@tool("Create an animated GIF from LAYERS like Photoshop: background layer at the bottom, an animated character layer above it, and an optional foreground layer on top. "
      "Motions: walk, run, fly, bounce, float, pulse, orbit, wave. The character image should be full-body on a plain solid-colour background (or a transparent PNG).",
      background=("string", "Background image path (bottom layer)"),
      character=("string", "Character image path (full body, plain solid background or transparent PNG)"),
      path=("string", "Output .gif path"),
      motion=("string", "walk | run | fly | bounce | float | pulse | orbit | wave (default walk)", "opt"),
      foreground=("string", "Optional transparent PNG drawn above the character (e.g. grass, frame)", "opt"),
      start_x=("string", "Start x as fraction 0-1 (optional)", "opt"), start_y=("string", "Start y as fraction 0-1 (optional)", "opt"),
      end_x=("string", "End x as fraction 0-1 (optional)", "opt"), end_y=("string", "End y as fraction 0-1 (optional)", "opt"),
      character_height=("string", "Character height as fraction of canvas height, default 0.35", "opt"),
      frames=("string", "Number of frames, default 24", "opt"), fps=("string", "Frames per second, default 12", "opt"),
      width=("string", "Output width in px, default 640", "opt"),
      remove_bg=("string", "true/false: cut out the character's solid background (default true)", "opt"),
      pingpong=("string", "true/false: go there and back, flipping the character (default false)", "opt"),
      shadow=("string", "true/false: soft ground shadow (default true)", "opt"))
def make_layered_gif(background, character, path, motion="walk", foreground="", start_x="", start_y="", end_x="", end_y="",
                     character_height="0.35", frames="24", fps="12", width="640", remove_bg="true", pingpong="false", shadow="true", **_ignored):
    need("PIL")
    import math
    from PIL import Image, ImageDraw, ImageFilter
    motion = (motion or "walk").strip().lower()
    if motion not in _GIF_MOTIONS: return f"ERROR: unknown motion '{motion}'. Use one of: " + ", ".join(_GIF_MOTIONS)
    m = _GIF_MOTIONS[motion]
    for p in (background, character) + ((foreground,) if foreground else ()):
        if not safe(p).is_file(): return f"ERROR: file not found: {p}"
    out = safe(path); out.parent.mkdir(parents=True, exist_ok=True)
    nf = int(min(max(_num(frames, 24), 4), 120)); rate = min(max(_num(fps, 12), 1), 30)
    W = int(min(max(_num(width, 640), 160), 1280))
    bg = Image.open(safe(background)).convert("RGBA")
    H = max(int(bg.height * W / bg.width), 1); bg = bg.resize((W, H), Image.LANCZOS)
    ch = Image.open(safe(character)).convert("RGBA")
    if _flag(remove_bg, True): ch = _cut_background(ch)
    box = ch.getchannel("A").getbbox()
    if not box: return "ERROR: the character image is completely transparent after background removal; try remove_bg=false or a plain-background image"
    ch = ch.crop(box)
    th = max(int(H * min(max(_num(character_height, 0.35), 0.05), 0.95)), 8)
    ch = ch.resize((max(int(ch.width * th / ch.height), 1), th), Image.LANCZOS)
    fg = Image.open(safe(foreground)).convert("RGBA").resize((W, H), Image.LANCZOS) if foreground else None
    sx = _num(start_x, m["start"][0]); sy = _num(start_y, m["start"][1])
    ex = _num(end_x, m["end"][0] if start_x == "" else sx); ey = _num(end_y, m["end"][1] if start_y == "" else sy)
    pp, shd = _flag(pingpong, False), _flag(shadow, True)
    travel = abs(ex - sx) + abs(ey - sy) > 0.01
    cycles = m.get("cycles", 1)
    frames_out = []
    for k in range(nf):
        t = k / nf
        u = (1 - abs(2 * t - 1)) if (pp and travel) else t
        cx, cy = sx + (ex - sx) * u, sy + (ey - sy) * u
        if "orbit" in m:
            a = 2 * math.pi * t; cx, cy = sx + m["orbit"] * math.cos(a) * H / W, sy + m["orbit"] * 0.6 * math.sin(a)
        hop = m.get("hop", 0) * abs(math.sin(math.pi * cycles * t))
        drift = m.get("drift", 0) * math.sin(2 * math.pi * t)
        tilt = m.get("sway", 0) * math.sin(2 * math.pi * cycles * t)
        sc = 1 + m.get("pulse", 0) * math.sin(2 * math.pi * t)
        sprite = ch.resize((max(int(ch.width * sc), 1), max(int(ch.height * sc), 1)), Image.LANCZOS) if sc != 1 else ch
        flipped = (ex < sx) != (pp and travel and t > 0.5)
        if flipped: sprite = sprite.transpose(Image.FLIP_LEFT_RIGHT)
        if tilt: sprite = sprite.rotate(tilt, resample=Image.BICUBIC, expand=True)
        px = int(cx * W - sprite.width / 2)
        ground = int(cy * H + th / 2)
        py = int(ground - sprite.height - hop * H + drift * H)
        frame = bg.copy()
        if shd:
            sw = max(int(ch.width * (0.9 - 0.4 * (hop / max(m.get("hop", 1e-6), 1e-6) if m.get("hop") else 0))), 4)
            sh = max(int(th * 0.12), 3)
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(layer).ellipse([int(cx * W - sw / 2), ground - sh // 2, int(cx * W + sw / 2), ground + sh // 2], fill=(0, 0, 0, 70))
            frame = Image.alpha_composite(frame, layer.filter(ImageFilter.GaussianBlur(2)))
        frame.alpha_composite(sprite, (max(px, 0), max(py, 0)), (max(-px, 0), max(-py, 0))) if (px < W and py < H and px + sprite.width > 0 and py + sprite.height > 0) else None
        if fg: frame = Image.alpha_composite(frame, fg)
        frames_out.append(frame.convert("RGB"))
    strip = Image.new("RGB", (W, H * min(4, nf)))
    for i, idx in enumerate(range(0, nf, max(nf // min(4, nf), 1))[:4]): strip.paste(frames_out[idx], (0, i * H))
    pal = strip.quantize(256, method=Image.MEDIANCUT, dither=Image.NONE)
    q = [f.quantize(palette=pal, dither=Image.NONE) for f in frames_out]
    q[0].save(out, save_all=True, append_images=q[1:], duration=int(1000 / rate), loop=0, disposal=2)
    return f"created GIF {path}: {nf} frames @ {rate:g} fps, {W}x{H}, motion={motion}, {out.stat().st_size // 1024} KB"
