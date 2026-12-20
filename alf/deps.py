"""Optional dependencies: detection and guarded installation."""
import importlib.util
import re
import shutil
import subprocess
import sys
from .core import tool

# ---------------------------------------------------------------- dependencies
DEPS = {   # key -> (kind, package name). Only these can ever be installed by the agent.
    # every package is pinned (a compromised new release is never pulled in by /install); versions = the ones in use and tested
    "ddgs": ("pip", "ddgs==9.16.1"), "bs4": ("pip", "beautifulsoup4==4.15.0"), "docx": ("pip", "python-docx==1.2.0"),
    "reportlab": ("pip", "reportlab==5.1.3"), "openpyxl": ("pip", "openpyxl==3.1.5"), "pptx": ("pip", "python-pptx==1.0.2"),
    "matplotlib": ("pip", "matplotlib==3.11.2"), "PIL": ("pip", "pillow==13.0.0"), "markdown": ("pip", "markdown==3.11.4"),
    "mlx_whisper": ("pip", "mlx-whisper==0.4.3"), "faster_whisper": ("pip", "faster-whisper==1.2.1"),
    # Newer optional packages are pinned to a reviewed version (repo, license, source, how they load data).
    "webrtcvad": ("pip", "webrtcvad-wheels==2.0.14.post1"),   # optional: better end-of-speech detection; MIT, Google WebRTC VAD (C)
    "kokoro_onnx": ("pip", "kokoro-onnx==0.6.1"),            # optional: natural English voice (/tts install en); MIT, no network/pickle
    "piper": ("pip", "piper-tts==1.8.0"),                    # optional: Persian voice (/tts install fa); GPL-3.0, Open Home Foundation, PyPI provenance
    "ffmpeg": ("sys", "ffmpeg"), "git": ("sys", "git"),
}

PENDING = set()


class MissingDependency(Exception):
    def __init__(self, key): super().__init__(key); self.key = key


def have(key):
    if DEPS[key][0] == "sys": return bool(shutil.which(key))
    if key == "webrtcvad":                       # usable if its compiled detector loads (its wrapper may be broken)
        return importlib.util.find_spec("_webrtcvad") is not None or importlib.util.find_spec("webrtcvad") is not None
    return importlib.util.find_spec(key) is not None


def need(key):
    if not have(key): raise MissingDependency(key)


def install_argv(key):
    kind, pkg = DEPS[key]
    if kind == "pip": return [sys.executable, "-m", "pip", "install", "--only-binary=:all:", pkg]   # wheels only: no setup.py runs at install
    if sys.platform == "darwin": return ["brew", "install", pkg]
    return None


def install_hint(key):
    argv = install_argv(key)
    return " ".join(argv) if argv else f"sudo apt install {DEPS[key][1]}   (or your distro's package manager)"


def _bare(pkg):
    return re.split(r"[=<>!~\[ ]", pkg.strip().lower(), maxsplit=1)[0]


def resolve_key(name):
    n = _bare(name.strip().lower().replace("pip install ", ""))
    for k, (_, pkg) in DEPS.items():
        if n in (k.lower(), _bare(pkg)): return k
    return None


def stt_key():
    import platform
    return "mlx_whisper" if sys.platform == "darwin" and platform.machine() == "arm64" else "faster_whisper"


def announce_missing(key):
    print(f"\n      ⚠️  missing dependency: {key}\n"
          f"         install it yourself : {install_hint(key)}\n"
          f"         or from this prompt : /install {key}   (the orchestrator may also ask you to approve it)\n")


@tool("Install ONE missing dependency from the built-in allowlist (pip package or ffmpeg/git). ALWAYS asks the user for approval first.",
      package=("string", "Dependency name, e.g. reportlab, python-docx, ffmpeg"))
def install_package(package):
    key = resolve_key(package)
    if not key: return f"ERROR: '{package}' is not in the allowlist: " + ", ".join(sorted({v[1] for v in DEPS.values()}))
    if have(key): return f"{key} is already installed"
    argv = install_argv(key)
    if not argv: return f"ERROR: cannot auto-install on this OS. Ask the user to run: {install_hint(key)}"
    if argv[0] == "brew" and not shutil.which("brew"): return "ERROR: Homebrew not found. Ask the user to run: " + install_hint(key)
    if input(f"      📦 INSTALL: {' '.join(argv)}\n      allow? [y/N] ").strip().lower() != "y": return "denied by user"
    r = subprocess.run(argv, capture_output=True, text=True, timeout=900)
    importlib.invalidate_caches()
    if r.returncode == 0 and have(key):
        PENDING.discard(key); return f"installed {key}"
    return f"ERROR: install failed (exit {r.returncode}): {r.stderr[-500:]}\nAsk the user to run manually: {install_hint(key)}"
