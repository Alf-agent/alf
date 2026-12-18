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
from pathlib import Path
try:
    import fcntl
except ImportError:
    fcntl = None
from openai import OpenAI
from . import settings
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


def synth(text, f, voice=""):
    f.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("say"):
        raw = f.with_suffix(".aiff")
        subprocess.run(["say", *(["-v", voice] if voice else []), "-o", str(raw), text], check=True)
    elif shutil.which("piper") and os.getenv("PIPER_MODEL"):
        raw = f.with_suffix(".wav")
        subprocess.run(["piper", "--model", os.getenv("PIPER_MODEL"), "--output_file", str(raw)], input=text, text=True, check=True)
    else:
        raise RuntimeError("no TTS engine: macOS 'say' or 'piper' (pip install piper-tts, set PIPER_MODEL) required")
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


def _mlx_transcribe(p, repo, lang):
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
    prev_pb = os.environ.get("HF_HUB_DISABLE_PROGRESS_BARS")
    if _is_stt_cached(repo, "mlx_whisper"):
        _quiet_hf_progress()
    try:
        res = mlx_whisper.transcribe(str(p), **kw)
    finally:
        if prev_pb is None: os.environ.pop("HF_HUB_DISABLE_PROGRESS_BARS", None)
        else: os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = prev_pb
    segs = res.get("segments") if isinstance(res, dict) else None
    if isinstance(segs, list) and segs:
        kept = [str(s.get("text", "")).strip() for s in segs if float(s.get("no_speech_prob", 0.0) or 0.0) < 0.75]
        return " ".join(x for x in kept if x).strip()
    return str((res or {}).get("text", "")).strip()


def transcribe_file(p, language=""):
    lang = (language or CFG.get("stt_lang") or os.getenv("STT_LANG", "")).strip()
    if have("mlx_whisper"):
        repo = _ensure_stt_model_permission(str(CFG.get("stt_model") or os.getenv("STT_MODEL", "mlx-community/whisper-large-v3-turbo")), "mlx_whisper")
        return _mlx_transcribe(p, repo, lang)
    if have("faster_whisper"):
        from faster_whisper import WhisperModel
        m = _ensure_stt_model_permission(str(CFG.get("stt_model") or os.getenv("STT_MODEL", "small")), "faster_whisper")
        segs, _ = WhisperModel(m, compute_type="int8").transcribe(
            str(p), language=lang or None, vad_filter=True, condition_on_previous_text=False, no_speech_threshold=0.6
        )
        return " ".join(s.text.strip() for s in segs)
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


def _record_vad(out, src_args, silence_sec=1.6, max_seconds=25, start_timeout_sec=10, quiet=False, stdin_stop=True, stop_event=None):
    """Record 16kHz mono PCM with adaptive noise floor until trailing silence after speech, Enter key, or max_seconds."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error", *src_args, "-f", "s16le", "-ar", "16000", "-ac", "1", "pipe:1"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    chunk_bytes = 3200  # 100ms @ 16kHz * 2 bytes
    max_chunks = max(int(max_seconds * 10), 10)
    sil_limit = max(int(silence_sec * 10), 6)
    wait_limit = max(int(start_timeout_sec * 10), 20)
    frames, baseline, noise, heard_speech, speech_streak, sil_chunks = [], [], 45.0, False, 0, 0
    is_tty = stdin_stop and sys.stdin.isatty()
    if not quiet:
        print(f"🎙️  listening (speak naturally; auto-stops on silence, or press Enter; max {max_seconds}s)...")
    try:
        for idx in range(max_chunks):
            if stop_event is not None and stop_event.is_set(): break
            raw = proc.stdout.read(chunk_bytes)
            if not raw: break
            frames.append(raw)
            samples = array.array("h"); samples.frombytes(raw[:len(raw) - (len(raw) % 2)])
            if samples:
                rms = math.sqrt(sum(s * s for s in samples) / len(samples))
                peak = max(abs(s) for s in samples)
                if idx < 2:
                    pass  # skip CoreAudio mic-open transient
                elif idx < 6:
                    baseline.append(rms)
                    noise = max(15.0, sum(baseline) / len(baseline))
                else:
                    thresh = max(65.0, min(noise * 2.2, 800.0))
                    is_speech = rms > thresh or (peak > max(320.0, noise * 5.0))
                    if is_speech:
                        speech_streak += 1
                        sil_chunks = 0
                        if speech_streak >= 2 or rms > thresh * 1.8:
                            heard_speech = True
                    else:
                        speech_streak = 0
                        if heard_speech:
                            sil_chunks += 1
                            if sil_chunks >= sil_limit: break
                        else:
                            noise = max(15.0, 0.85 * noise + 0.15 * rms)
                            if idx >= wait_limit: break
            if is_tty:
                try:
                    if select.select([sys.stdin], [], [], 0)[0]:
                        sys.stdin.readline(); break
                except Exception: pass
    finally:
        proc.terminate()
        try: _, err = proc.communicate(timeout=3)
        except Exception:
            proc.kill(); _, err = proc.communicate()
    if not frames:
        raise RuntimeError(_mic_error(err.decode("utf-8", "replace") if isinstance(err, bytes) else err))
    if not heard_speech:
        return False
    with wave.open(str(out), "wb") as wf:
        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(b"".join(frames))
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
    bin_dir = settings.global_dir() / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(_MACOS_MIC_BUSY_SWIFT.encode("utf-8")).hexdigest()[:12]
    src = bin_dir / "alf_mic_busy.swift"
    exe = bin_dir / f"alf_mic_busy_{digest}"
    if exe.is_file(): return exe
    src.write_text(_MACOS_MIC_BUSY_SWIFT, encoding="utf-8")
    r = subprocess.run(["swiftc", "-O", str(src), "-o", str(exe)], capture_output=True, text=True, timeout=60, check=False)
    return exe if r.returncode == 0 and exe.is_file() else None


def is_mic_busy_by_other():
    """Return True if another process/app (e.g. Zoom/Teams/another Alf) currently holds the microphone."""
    if _CAPTURING or is_speaking():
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
    if sys.platform == "darwin" and shutil.which("swiftc"):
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


def listen_with_cues(seconds=0, silence_sec=1.6, max_seconds=25, language="", auto_stop=False, on_recorded=None, quiet=False, start_timeout_sec=10, stdin_stop=True, stop_event=None):
    """Record speech from the microphone and return {'text': str, 'tone': str}.
    By default (seconds=0, auto_stop=False), records until the user presses Enter.
    """
    out = Path(tempfile.gettempdir()) / "agent_listen.wav"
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
    ok, stats = _prepare_audio_for_stt(out)
    if not ok:
        return {"text": "", "tone": ""}
    text = transcribe_file(out, language or CFG.get("stt_lang") or os.getenv("STT_LANG", ""))
    low = text.strip().lower()
    if low in _SILENCE_HALLUCINATIONS and (stats["peak"] < 600 or stats["active_pct"] < 8):
        return {"text": "", "tone": ""}
    return {"text": text, "tone": stats["tone"] if text else ""}


def listen(seconds=0, silence_sec=1.5, max_seconds=25, language="", auto_stop=False, on_recorded=None, quiet=False, start_timeout_sec=10, stdin_stop=True, stop_event=None):
    return listen_with_cues(seconds=seconds, silence_sec=silence_sec, max_seconds=max_seconds, language=language, auto_stop=auto_stop, on_recorded=on_recorded, quiet=quiet, start_timeout_sec=start_timeout_sec, stdin_stop=stdin_stop, stop_event=stop_event)["text"]


_SPEAK_LOCK = threading.Lock()
_SPEAK_PROC = None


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


def _audio_player_cmd(wav_path):
    if shutil.which("afplay"): return ["afplay", str(wav_path)]
    if shutil.which("ffplay"): return ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", str(wav_path)]
    if shutil.which("aplay"): return ["aplay", "-q", str(wav_path)]
    return None


def speak(text, wait=False, voice="", rate=0):
    global _SPEAK_PROC  # pylint: disable=global-statement
    clean = clean_for_speech(text)
    if not clean: return
    stop_speaking()
    v = str(voice or CFG.get("voice") or "").strip()
    r = int(rate or CFG.get("speech_rate") or 0)
    cmd = None
    if shutil.which("say"):
        cmd = ["say", *(["-v", v] if v else []), *(["-r", str(r)] if r > 0 else []), clean[:4000]]
    elif shutil.which("piper") and os.getenv("PIPER_MODEL"):
        wav = Path(tempfile.gettempdir()) / "alf_speak.wav"
        synth(clean[:4000], wav, v)
        cmd = _audio_player_cmd(wav)
    if not cmd: return
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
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
        res = listen_with_cues(seconds=int(seconds or 0), language=language)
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
        if not (shutil.which("say") or (shutil.which("piper") and os.getenv("PIPER_MODEL"))):
            return "ERROR: no TTS engine found (macOS 'say' or 'piper' with PIPER_MODEL required)"
        speak(text, wait=True, voice=voice)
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
    lst = out.with_suffix(".txt")
    lines = []
    for p in imgs: lines += [f"file '{str(p).replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}'", f"duration {int(seconds_per_image)}"]
    lines.append(lines[-2]); lst.write_text("\n".join(lines))
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(lst)]
    if audio: cmd += ["-i", str(safe(audio))]
    cmd += ["-vf", "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,format=yuv420p",
            "-r", "30", "-c:v", "libx264"] + (["-c:a", "aac", "-shortest"] if audio else []) + [str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True); lst.unlink(missing_ok=True)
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
