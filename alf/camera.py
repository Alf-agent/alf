"""Camera capture and multimodal vision analysis tools."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

from openai import OpenAI

from . import models, settings
from .core import CFG, ROOT, client, confirm, safe, tool
from .deps import MissingDependency, need

_VISION_HINT_RE = re.compile(
    r"(?:^|[-_:/])(?:vl|vision|llava|minicpm-v|moondream|bakllava|qwen2\.5-?vl|qwen3-?vl|qwen3\.?5|gemma3|llama3\.2-vision|mistral-small3|pixtral|internvl|gpt-4o|gpt-4\.1|gpt-5|gemini|claude-(?:3|sonnet-4|opus-4|haiku-4))",
    re.I,
)


def _strip_think(text):
    return re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S).strip()


def list_cameras():
    """Return available camera devices as [(id_or_path, label), ...]."""
    if sys.platform == "darwin":
        if not shutil.which("ffmpeg"): return []
        r = subprocess.run(["ffmpeg", "-f", "avfoundation", "-list_devices", "true", "-i", ""], capture_output=True, text=True, check=False)
        out, in_video = [], False
        for ln in (r.stderr or "").splitlines():
            if "AVFoundation video devices:" in ln: in_video = True; continue
            if "AVFoundation audio devices:" in ln: break
            if in_video:
                m = re.search(r"\[(\d+)\]\s+(.+)$", ln)
                if m: out.append((m.group(1), m.group(2).strip()))
        return out
    if sys.platform.startswith("linux"):
        return [(str(p), p.name) for p in sorted(Path("/dev").glob("video*"))]
    return [("0", "default camera")]


def default_camera():
    """Pick configured or first non-screen camera device."""
    cfg_dev = str(CFG.get("camera_device") or os.getenv("CAMERA_DEVICE", "")).strip()
    if cfg_dev: return cfg_dev
    cams = list_cameras()
    for dev, label in cams:
        if "capture screen" not in label.lower(): return dev
    return cams[0][0] if cams else ("0" if sys.platform == "darwin" else "/dev/video0")


_MACOS_CAM_SWIFT = r"""
import AVFoundation
import Foundation

final class PhotoCaptureDelegate: NSObject, AVCapturePhotoCaptureDelegate {
    let outURL: URL
    let done = DispatchSemaphore(value: 0)
    var errMsg: String?

    init(outURL: URL) { self.outURL = outURL }

    func photoOutput(_ output: AVCapturePhotoOutput, didFinishProcessingPhoto photo: AVCapturePhoto, error: Error?) {
        defer { done.signal() }
        if let error = error { errMsg = error.localizedDescription; return }
        guard let data = photo.fileDataRepresentation() else { errMsg = "empty photo data"; return }
        do { try data.write(to: outURL) } catch { errMsg = error.localizedDescription }
    }
}

guard CommandLine.arguments.count >= 2 else {
    fputs("usage: alf_cam <output.jpg> [device]\n", stderr)
    exit(1)
}
let outURL = URL(fileURLWithPath: CommandLine.arguments[1])
let devArg = CommandLine.arguments.count >= 3 ? CommandLine.arguments[2] : ""

let status = AVCaptureDevice.authorizationStatus(for: .video)
if status == .denied || status == .restricted {
    fputs("Camera permission denied. Enable Camera access for your terminal in System Settings > Privacy & Security > Camera.\n", stderr)
    exit(2)
}
if status == .notDetermined {
    let authSem = DispatchSemaphore(value: 0)
    var granted = false
    AVCaptureDevice.requestAccess(for: .video) { ok in granted = ok; authSem.signal() }
    _ = authSem.wait(timeout: .now() + 30)
    if !granted {
        fputs("Camera permission not granted.\n", stderr)
        exit(2)
    }
}

var deviceTypes: [AVCaptureDevice.DeviceType] = [.builtInWideAngleCamera]
if #available(macOS 13.0, *) { deviceTypes.append(.continuityCamera) }
if #available(macOS 14.0, *) { deviceTypes.append(.external) }
let devices = AVCaptureDevice.DiscoverySession(deviceTypes: deviceTypes, mediaType: .video, position: .unspecified).devices

var chosen: AVCaptureDevice?
if !devArg.isEmpty {
    if let idx = Int(devArg), idx >= 0, idx < devices.count {
        chosen = devices[idx]
    } else {
        chosen = devices.first { $0.localizedName.localizedCaseInsensitiveContains(devArg) || $0.uniqueID == devArg }
    }
}
if chosen == nil { chosen = AVCaptureDevice.default(for: .video) ?? devices.first }
guard let device = chosen else {
    fputs("No camera device found.\n", stderr)
    exit(3)
}

let session = AVCaptureSession()
session.sessionPreset = .photo
let input: AVCaptureDeviceInput
do { input = try AVCaptureDeviceInput(device: device) } catch {
    fputs("Cannot open camera: \(error.localizedDescription)\n", stderr)
    exit(4)
}
guard session.canAddInput(input) else { fputs("Cannot add camera input.\n", stderr); exit(4) }
session.addInput(input)

let output = AVCapturePhotoOutput()
guard session.canAddOutput(output) else { fputs("Cannot add photo output.\n", stderr); exit(4) }
session.addOutput(output)

session.startRunning()
Thread.sleep(forTimeInterval: 0.7)

let delegate = PhotoCaptureDelegate(outURL: outURL)
output.capturePhoto(with: AVCapturePhotoSettings(), delegate: delegate)
if delegate.done.wait(timeout: .now() + 10) == .timedOut {
    session.stopRunning()
    fputs("Camera capture timed out.\n", stderr)
    exit(5)
}
session.stopRunning()
if let err = delegate.errMsg { fputs("Photo capture error: \(err)\n", stderr); exit(6) }
"""


def _ensure_macos_cam_bin():
    bin_dir = settings.global_dir() / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(_MACOS_CAM_SWIFT.encode("utf-8")).hexdigest()[:12]
    src = bin_dir / "alf_cam.swift"
    exe = bin_dir / f"alf_cam_{digest}"
    if exe.is_file(): return exe
    src.write_text(_MACOS_CAM_SWIFT, encoding="utf-8")
    r = subprocess.run(["swiftc", "-O", str(src), "-o", str(exe)], capture_output=True, text=True, timeout=60, check=False)
    if r.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"failed to build macOS camera helper: {(r.stderr or '')[-300:]}")
    return exe


def _capture_macos_native(out, dev):
    exe = _ensure_macos_cam_bin()
    cmd = [str(exe), str(out)] + ([str(dev)] if str(dev or "").strip() else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=False)
    if r.returncode == 2:
        raise RuntimeError((r.stderr or "Camera permission denied.").strip())
    if r.returncode == 0 and out.is_file() and out.stat().st_size > 0:
        return out
    raise RuntimeError((r.stderr or f"macOS camera helper failed (exit {r.returncode})").strip())


def _is_black_frame(path):
    """Return True only when every pixel in the captured frame is pure black (YMAX == 0)."""
    try:
        from PIL import Image  # pylint: disable=import-outside-toplevel
        with Image.open(path) as im:
            ext = im.convert("L").getextrema()
            return ext == (0, 0)
    except ImportError: pass
    if shutil.which("ffmpeg"):
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(path), "-vf", "signalstats,metadata=mode=print:file=-", "-f", "null", "-"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        m = re.search(r"lavfi\.signalstats\.YMAX=(\d+)", r.stdout or "")
        if m: return int(m.group(1)) == 0
    return False


def _capture_ffmpeg(out, dev):
    need("ffmpeg")
    warmup = max(int(os.getenv("CAMERA_WARMUP_FRAMES", "30") or 30), 1)
    tail = ["-frames:v", str(warmup), "-vf", "format=yuvj420p", "-update", "1", "-q:v", "2", str(out)]
    if sys.platform == "darwin":
        idx = dev if ":" in dev else f"{dev}:none"
        attempts = [
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation", "-framerate", "30", "-video_size", "1280x720", "-i", idx, *tail],
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation", "-framerate", "30", "-i", idx, *tail],
            ["ffmpeg", "-y", "-loglevel", "error", "-f", "avfoundation", "-i", idx, *tail],
        ]
    elif sys.platform.startswith("linux"):
        src = dev if str(dev).startswith("/dev/") else f"/dev/video{dev}"
        attempts = [["ffmpeg", "-y", "-loglevel", "error", "-f", "v4l2", "-i", src, *tail]]
    else:
        src = dev if str(dev).startswith("video=") else f"video={dev}"
        attempts = [["ffmpeg", "-y", "-loglevel", "error", "-f", "dshow", "-i", src, *tail]]
    last_err = ""
    for cmd in attempts:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
        if r.returncode == 0 and out.is_file() and out.stat().st_size > 0: return out
        last_err = (r.stderr or "").strip()
    perm_hint = " (allow Camera access for your terminal in System Settings > Privacy & Security > Camera)" if sys.platform == "darwin" else ""
    raise RuntimeError(f"camera capture failed{perm_hint}: {last_err[-400:]}")


def _capture_cv2(out, dev):
    import cv2  # pylint: disable=import-outside-toplevel
    idx = int(dev) if str(dev).isdigit() else dev
    cap = cv2.VideoCapture(idx)
    if not cap.isOpened(): raise RuntimeError(f"cannot open camera device {dev}")
    try:
        ok, frame = False, None
        for _ in range(20): ok, frame = cap.read()
        if not ok or frame is None: raise RuntimeError("camera returned an empty frame")
        if not cv2.imwrite(str(out), frame): raise RuntimeError(f"failed to write {out}")
    finally:
        cap.release()
    return out


def capture_frame(out_path, device=""):
    """Capture one image frame from the camera into out_path."""
    out = Path(out_path); out.parent.mkdir(parents=True, exist_ok=True)
    dev = str(device or "").strip() or default_camera()
    captured = False
    if sys.platform == "darwin" and shutil.which("swiftc"):
        try:
            _capture_macos_native(out, dev)
            captured = True
        except RuntimeError as e:
            if "permission" in str(e).lower(): raise
    if not captured:
        if shutil.which("ffmpeg"): _capture_ffmpeg(out, dev)
        else:
            try: _capture_cv2(out, dev)
            except ImportError: need("ffmpeg")
    if _is_black_frame(out):
        raise RuntimeError(
            "camera captured a completely black frame (all pixels 0). "
            "Check that the laptop lid/camera cover is open and Camera permission is enabled for your terminal in System Settings > Privacy & Security > Camera."
        )
    return out


def _encode_image(path, max_dim=1280):
    """Return (mime, base64_str), resizing large images when Pillow is installed to save tokens."""
    p = Path(path)
    if not p.is_file(): raise FileNotFoundError(f"image not found: {path}")
    ext = p.suffix.lower()
    mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
    raw = p.read_bytes()
    try:
        from PIL import Image  # pylint: disable=import-outside-toplevel
        with Image.open(io.BytesIO(raw)) as im:
            if max(im.size) > max_dim or ext not in (".jpg", ".jpeg", ".png", ".webp"):
                im = im.convert("RGB")
                im.thumbnail((max_dim, max_dim), Image.LANCZOS)
                buf = io.BytesIO(); im.save(buf, format="JPEG", quality=85)
                raw, mime = buf.getvalue(), "image/jpeg"
    except ImportError: pass
    return mime, base64.b64encode(raw).decode("ascii")


def _ollama_root(base_url):
    u = str(base_url or "").rstrip("/")
    return u[:-3] if u.endswith("/v1") else u


def _ollama_supports_vision(base_url, model):
    """Return True/False if Ollama /api/show reports capabilities, else None."""
    if not settings.is_local(base_url) or not model: return None
    try:
        req = urllib.request.Request(
            _ollama_root(base_url) + "/api/show",
            data=json.dumps({"model": model}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=2) as r:
            caps = json.loads(r.read()).get("capabilities")
        if isinstance(caps, list): return "vision" in caps
    except Exception: pass
    return None


_APPROVED_REMOTE_VISION = set()


def _save_vision_setting(model, base_url="", key=""):
    data = settings.read_layer("global")
    vis = data.get("vision") if isinstance(data.get("vision"), dict) else {}
    vis["model"] = model
    if base_url: vis["url"] = base_url
    else: vis.pop("url", None)
    if key: vis["key"] = key
    else: vis.pop("key", None)
    data["vision"] = vis
    settings.write_layer("global", data)
    settings.reload_settings()
    target_url = base_url or CFG["base_url"]
    if not settings.is_local(target_url):
        _APPROVED_REMOTE_VISION.add((str(target_url).rstrip("/"), model))


def _prompt_vision_setup():
    """Interactively set up a local Ollama or cloud vision model and save it to global settings."""
    if not sys.stdin.isatty(): return None
    print("\n⚠ No vision-capable model is configured or pulled yet (current model does not support images).")
    has_ollama = bool(shutil.which("ollama")) and settings.is_local(CFG.get("base_url", ""))
    if has_ollama:
        print("  1) Pull a local Ollama vision model: moondream (~1.7 GB, fast)")
        print("  2) Pull a local Ollama vision model: qwen3-vl:4b (~3.3 GB, accurate)")
        print("  3) Pull a local Ollama vision model: gemma3:4b (~3.3 GB)")
        print("  4) Configure a cloud vision provider (gemini / openai / openrouter)")
        print("  5) Enter a custom vision model name")
        choice = input("  choose 1-5 (Enter cancels): ").strip().lower()
        local_picks = {"1": "moondream", "2": "qwen3-vl:4b", "3": "gemma3:4b"}
        if choice in local_picks:
            m = local_picks[choice]
            print(f"  pulling {m} with ollama...")
            r = subprocess.run(["ollama", "pull", m], check=False)
            if r.returncode != 0: raise RuntimeError(f"ollama pull {m} failed (exit {r.returncode})")
            _save_vision_setting(m)
            return OpenAI(base_url=CFG["base_url"], api_key=CFG.get("api_key") or "none", timeout=120, max_retries=1), m
        if choice == "4":
            prov = (input("  provider (gemini / openai / openrouter) [gemini]: ").strip().lower() or "gemini")
            if prov in models.PRESETS and models.setup_provider(prov):
                agent_name = models.ensure(prov)
                if agent_name:
                    m = settings.merged()["models"]
                    entry = next((n for n in m if n == getattr(models.AGENTS[agent_name].llm, "model", "")), "")
                    if entry:
                        _save_vision_setting(entry, m[entry].get("base_url", ""), m[entry].get("token", ""))
                        return _configured_vision_target()
            return None
        if choice == "5":
            m = input("  vision model name: ").strip()
            if not m: return None
            url = input(f"  base URL [{CFG['base_url']}]: ").strip()
            _save_vision_setting(m, url if url and url != CFG["base_url"] else "")
            return _configured_vision_target()
        return None
    prov = input("  configure vision provider (gemini / openai / openrouter, Enter cancels): ").strip().lower()
    if prov in models.PRESETS and models.setup_provider(prov):
        agent_name = models.ensure(prov)
        if agent_name:
            m = settings.merged()["models"]
            entry = next((n for n in m if n == getattr(models.AGENTS[agent_name].llm, "model", "")), "")
            if entry:
                _save_vision_setting(entry, m[entry].get("base_url", ""), m[entry].get("token", ""))
                return _configured_vision_target()
    return None


def _configured_vision_target():
    """Return (openai_client, model_id) for vision analysis."""
    vmodel = str(CFG.get("vision_model") or "").strip()
    vurl = str(CFG.get("vision_url") or "").strip()
    vkey = str(CFG.get("vision_key") or "").strip()
    models_cfg = settings.merged().get("models", {})
    if vmodel:
        entry = models_cfg.get(vmodel) or {}
        url = vurl or entry.get("base_url") or CFG["base_url"]
        key = vkey or settings.resolve_secret(entry.get("token", "")) or CFG.get("api_key") or "none"
        return OpenAI(base_url=url, api_key=key or "none", timeout=120, max_retries=1), vmodel
    cur = str(CFG.get("model") or "")
    cur_cap = _ollama_supports_vision(CFG.get("base_url", ""), cur)
    if cur_cap is True or (cur_cap is None and _VISION_HINT_RE.search(cur)):
        return client, cur
    for name, entry in models_cfg.items():
        url = entry.get("base_url") or CFG["base_url"]
        if not settings.is_local(url): continue
        cap = _ollama_supports_vision(url, name)
        if cap is True or (cap is None and _VISION_HINT_RE.search(name)):
            return OpenAI(base_url=url, api_key="none", timeout=120, max_retries=1), name
    for mid in models.local_ids():
        if not settings.is_local(CFG.get("base_url", "")): break
        cap = _ollama_supports_vision(CFG.get("base_url", ""), mid)
        if cap is True or (cap is None and _VISION_HINT_RE.search(mid)):
            return client, mid
    return client, cur


def analyze_image(image_path, question="Describe what you see clearly and concisely."):
    """Send an image file to a vision-capable model and return its text response."""
    mime, b64 = _encode_image(image_path)
    c, model = _configured_vision_target()
    prompt = str(question or "").strip() or "Describe what you see clearly and concisely."
    messages = [{"role": "user", "content": [
        {"type": "text", "text": prompt},
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
    ]}]
    if not str(CFG.get("vision_model") or "").strip() and _ollama_supports_vision(CFG.get("base_url", ""), model) is False:
        setup = _prompt_vision_setup()
        if setup: c, model = setup
    target_url = str(getattr(c, "base_url", CFG["base_url"])).rstrip("/")
    if not settings.is_local(target_url) and (target_url, model) not in _APPROVED_REMOTE_VISION:
        if not confirm(f"Send image to remote vision server {target_url} (model {model})?"):
            raise RuntimeError("cancelled by user (remote image upload was not approved)")
        _APPROVED_REMOTE_VISION.add((target_url, model))
    try:
        resp = c.chat.completions.create(model=model, messages=messages, temperature=0.1)
    except Exception as e:
        err_txt = str(e)
        if "multimodal" in err_txt.lower() or "vision" in err_txt.lower() or "image" in err_txt.lower():
            setup = _prompt_vision_setup()
            if setup:
                c, model = setup
                resp = c.chat.completions.create(model=model, messages=messages, temperature=0.1)
                return _strip_think(next(iter(resp.choices)).message.content)
        raise RuntimeError(
            f"vision model '{model}' failed ({type(e).__name__}: {err_txt[:220]}). "
            "Set a vision-capable model with: /settings set vision.model <model>  (e.g. ollama pull qwen3-vl:4b, or use gemini/gpt-4o)"
        ) from None
    return _strip_think(next(iter(resp.choices)).message.content)


@tool("Capture a photo from the webcam/camera and save it inside the workspace.",
      path=("string", "Output image path, default media/camera.jpg", False),
      device=("string", "Optional camera device index or path", False))
def capture_camera(path="media/camera.jpg", device=""):
    try:
        target = safe(path or f"media/camera_{time.strftime('%Y%m%d_%H%M%S')}.jpg")
        capture_frame(target, device=device)
        return f"captured camera image {target.relative_to(ROOT)}"
    except MissingDependency:
        raise
    except Exception as e:
        return f"ERROR: {e}"


@tool("Inspect an existing image file in the workspace using a vision model and answer a question about it.",
      path=("string", "Image path inside the workspace"),
      question=("string", "What to look for or answer about the image", False))
def inspect_image(path, question="Describe what you see clearly and concisely."):
    try:
        target = safe(path)
        if not target.is_file(): return f"ERROR: image not found: {path}"
        return analyze_image(target, question)
    except MissingDependency:
        raise
    except Exception as e:
        return f"ERROR: {e}"


def observe_user_camera(image_path, user_prompt=""):
    """Analyze a camera frame for visual context plus the user's apparent facial expression/emotion."""
    q = (
        "Observe this webcam photo concisely and factually in 2-4 sentences: "
        "(1) what is visible (people, objects, text, setting), and "
        "(2) if a person is visible, their facial expression, posture, and apparent emotion/mood "
        "(e.g. happy, focused, tired, frustrated, confused, neutral; or say no person visible). "
        + (f"Focus especially on details relevant to the user's request: {user_prompt}" if user_prompt else "")
    )
    return analyze_image(image_path, q)


@tool("Capture a live frame from the camera and read/analyze what the camera sees right now, including user expression/emotion.",
      question=("string", "What to look for or answer about the camera view", False),
      save_to=("string", "Optional workspace path to keep the captured photo, e.g. media/cam.jpg", False),
      device=("string", "Optional camera device index or path", False))
def read_camera(question="Describe what you see in front of the camera (objects, text, and the user's apparent expression/emotion if visible).", save_to="", device=""):
    try:
        if save_to:
            target = safe(save_to)
            capture_frame(target, device=device)
            ans = observe_user_camera(target, question)
            return f"[saved {target.relative_to(ROOT)}]\n{ans}"
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td) / "camera.jpg"
            capture_frame(tmp, device=device)
            return observe_user_camera(tmp, question)
    except MissingDependency:
        raise
    except Exception as e:
        return f"ERROR: {e}"
