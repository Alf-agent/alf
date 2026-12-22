"""Shared state: config, LLM client, workspace root, tool registry."""
import faulthandler
import json
import os
import sys
import threading
import time
from pathlib import Path

from openai import OpenAI

CFG = {
    "base_url": os.getenv("AGENT_BASE_URL", "http://localhost:11434/v1"),
    "model": os.getenv("AGENT_MODEL", "qwen3:8b"),
    "yes": False,
    "service_mode": False,
    "max_steps": 25,
    "speak": False,
    "image_backend": os.getenv("IMAGE_BACKEND", "a1111"),      # a1111 | openai
    "image_url": os.getenv("IMAGE_URL", "http://127.0.0.1:7860"),
    "image_model": os.getenv("IMAGE_MODEL", ""),
    "image_key": os.getenv("IMAGE_API_KEY", "none"),
    "vision_model": os.getenv("VISION_MODEL", ""),
    "vision_url": os.getenv("VISION_URL", ""),
    "vision_key": os.getenv("VISION_API_KEY", ""),
    "camera_device": os.getenv("CAMERA_DEVICE", ""),
    "mic_device": os.getenv("MIC_DEVICE", ""),
    "voice": os.getenv("ALF_VOICE", ""),
    "speech_rate": int(os.getenv("ALF_SPEECH_RATE", "0") or 0),
    "stt_lang": os.getenv("STT_LANG", ""),
    "stt_url": os.getenv("STT_URL", ""),
    "stt_model": os.getenv("STT_MODEL", ""),
    "stt_key": os.getenv("STT_API_KEY", ""),
}

_STACK = []
def _stack_dumps():
    """With ALF_TRACE=1, write the stack of every thread to ~/.alf/stack.log every ALF_STACK_EVERY seconds (default 20): shows where Alf is stuck."""
    if _STACK or os.getenv("ALF_TRACE") != "1": return
    (Path.home() / ".alf").mkdir(parents=True, exist_ok=True)
    # faulthandler needs this file to stay open for the process lifetime.
    _STACK.append(open(Path.home() / ".alf" / "stack.log", "a", encoding="utf-8"))  # pylint: disable=consider-using-with
    faulthandler.dump_traceback_later(int(os.getenv("ALF_STACK_EVERY", "20")), repeat=True, file=_STACK[0])

def _trace(c):
    """ALF_TRACE=1 logs every model call (start, duration, sizes, reasoning size) to ~/.alf/trace.log. It changes nothing else."""
    _stack_dumps()
    if os.getenv("ALF_TRACE") != "1": return
    create, log = c.chat.completions.create, Path.home() / ".alf" / "trace.log"
    def put(line):
        log.parent.mkdir(parents=True, exist_ok=True)
        with open(log, "a", encoding="utf-8") as f: f.write(line + "\n")
    def wrapped(*a, **kw):
        t0, m = time.time(), kw.get("messages") or []
        pchars = sum(sum(len(str(p.get("text", ""))) for p in x.get("content", [])) if isinstance(x.get("content"), list) else len(str(x.get("content", ""))) for x in m)
        info = (f"{time.strftime('%H:%M:%S')} {threading.current_thread().name} model={kw.get('model')} tools={'yes' if kw.get('tools') else 'no'} "
                f"msgs={len(m)} prompt_chars={pchars}")
        put(info + " START")
        res = "ERROR"
        try:
            r = create(*a, **kw)
            try:
                msg = r.choices[0].message; content = msg.content or ""
                think = getattr(msg, "reasoning", None) or getattr(msg, "reasoning_content", None) or ""
                res = f"ok reply_chars={len(content)} reasoning_chars={len(think)} think_tag_in_reply={'<think>' in content} tool_calls={len(msg.tool_calls or [])}"
            except Exception: res = "ok (stream or unknown shape)"
            return r
        except BaseException as e:
            res = f"ERROR {type(e).__name__}: {str(e)[:150]}"; raise
        finally: put(f"{info} END took={time.time() - t0:.1f}s {res}")
    c.chat.completions.create = wrapped

STT_LOCK, STT_ACTIVE = threading.Lock(), [0]   # how many transcriptions are running right now (model calls give them priority)
MODEL_ALIAS = {}   # model -> the variant actually called (e.g. qwen3:8b -> qwen3:8b-alf with a bigger context; see ollama_ctx)


def _aliased(c):
    create = c.chat.completions.create
    def call(*a, **kw):
        if kw.get("model") in MODEL_ALIAS: kw["model"] = MODEL_ALIAS[kw["model"]]
        if STT_ACTIVE[0] and "localhost" in str(CFG.get("base_url", "")) + str(CFG.get("base_url", "")).replace("127.0.0.1", "localhost"):
            t0 = time.time()                       # a local model shares the GPU with Whisper: let the transcription finish first
            while STT_ACTIVE[0] and time.time() - t0 < 20: time.sleep(0.1)
        return create(*a, **kw)
    c.chat.completions.create = call


def write_private(path, text):
    """Write a file only you can read (0600), atomically: a unique temp file created with 0600, then renamed over the target."""
    import tempfile  # pylint: disable=import-outside-toplevel
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix="." + path.name + ".", suffix=".tmp")   # mkstemp creates it 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f: f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


_BUILD_LOCK = threading.Lock()


def build_swift_helper(source, stem, bin_dir):
    """Compile a small Swift helper once. It is built in a private temp folder and moved into place only when complete,
    so a killed or failed build never leaves a half-written binary that later runs. Returns the path; raises on failure."""
    import hashlib, shutil, subprocess, tempfile  # pylint: disable=import-outside-toplevel,multiple-imports
    bin_dir = Path(bin_dir); bin_dir.mkdir(parents=True, exist_ok=True)
    exe = bin_dir / f"{stem}_{hashlib.sha256(source.encode('utf-8')).hexdigest()[:12]}"
    with _BUILD_LOCK:
        if exe.is_file(): return exe
        tmp = Path(tempfile.mkdtemp(prefix="alf_build_"))
        try:
            (tmp / f"{stem}.swift").write_text(source, encoding="utf-8")
            r = subprocess.run(["swiftc", "-O", str(tmp / f"{stem}.swift"), "-o", str(tmp / "out")], capture_output=True, text=True, timeout=120, check=False)
            if r.returncode != 0 or not (tmp / "out").is_file(): raise RuntimeError(f"could not build {stem}: {(r.stderr or '')[-300:]}")
            os.replace(tmp / "out", exe)
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(f"building {stem} timed out") from e
        finally: shutil.rmtree(tmp, ignore_errors=True)
    return exe


class _Client:
    """Proxy so every module keeps using `client` while /model can swap the real connection."""
    def __init__(self, base_url, api_key): self.configure(base_url, api_key)

    def configure(self, base_url, api_key):
        self._c = OpenAI(base_url=base_url, api_key=api_key or "local"); self.base_url, self.api_key = base_url, api_key
        _trace(self._c)
        _aliased(self._c)

    def __getattr__(self, name): return getattr(self.__dict__["_c"], name)

client = _Client(CFG["base_url"], "")

ROOT = Path.cwd().resolve()

REG = {}


def tool(desc, **params):
    def deco(fn):
        REG[fn.__name__] = {"fn": fn, "desc": desc, "params": params}
        return fn
    return deco


def schema(name):
    t, props, req = REG[name], {}, []
    for k, (typ, d, *opt) in t["params"].items():
        p = {"type": typ, "description": d}
        if typ == "array": p["items"] = {"type": "string"}
        props[k] = p
        if not opt: req.append(k)
    return {"type": "function", "function": {"name": name, "description": t["desc"],
            "parameters": {"type": "object", "properties": props, "required": req}}}


def safe(p):
    full = (ROOT / p).resolve()
    if full != ROOT and ROOT not in full.parents:
        raise ValueError(f"path escapes workspace: {p}")
    return full


# def confirm(msg):
#     print(f"      {msg}")
#     return CFG["yes"] or input("      allow? [y/N] ").strip().lower() == "y"


def as_list(v):
    if isinstance(v, list): return v
    try: return json.loads(v)
    except Exception: return [x.strip() for x in str(v).split(",") if x.strip()]


ASK_HOOKS = []       # callables(question) -> answer str, or None to fall through (the voice service asks out loud)
CONFIRM_HOOKS = []   # callables(msg) -> True / False, or None to fall through (e.g. the voice service asks out loud)


def confirm(msg):
    if not CFG["yes"]:
        for hook in list(CONFIRM_HOOKS):
            answer = hook(msg)
            if answer is not None: return bool(answer)
    # These imports stay lazy to avoid core <-> cognition initialization cycles.
    from .cognition import Panel, Text, UI, _RICH, _emit, ui_input  # pylint: disable=import-outside-toplevel
    if CFG["yes"]: _emit(("  ✓ auto-approved: ", "grey50"), (str(msg), "grey62")); return True
    from .cognition import plain  # pylint: disable=import-outside-toplevel
    msg = plain(msg)
    if _RICH: UI.print(Panel(Text(str(msg)), title="Allow?", border_style="yellow", expand=False))
    else: print("      " + str(msg))
    return ui_input("  allow? [y/N] ").strip().lower() == "y"

def confirm_strict(msg):
    """Like confirm(), but never auto-approved: /yes and service settings cannot answer it. Used for actions done in the
    user's name (posting, accepting, messaging...). The voice service may still ask it out loud."""
    for hook in list(CONFIRM_HOOKS):
        answer = hook(msg)
        if answer is not None: return bool(answer)
    from . import cognition  # pylint: disable=import-outside-toplevel
    msg, ui_input = cognition.plain(msg), cognition.ui_input
    if cognition._RICH:  # pylint: disable=protected-access
        cognition.UI.print(cognition.Panel(cognition.Text(str(msg)), title="Allow? (asked every time)", border_style="red", expand=False))
    else: print("      " + str(msg))
    return ui_input("  allow? type yes to allow [no]: ").strip().lower() in ("yes", "y")

def set_root(path):
    """Change the workspace root everywhere (every module keeps its own copy of ROOT)."""
    global ROOT  # pylint: disable=global-statement
    ROOT = Path(path).expanduser().resolve(); ROOT.mkdir(parents=True, exist_ok=True)
    prefix = __name__.rsplit(".", 1).pop(0) + "."
    for name, mod in list(sys.modules.items()):
        if name.startswith(prefix) and hasattr(mod, "ROOT"): mod.ROOT = ROOT
    try:
        from .settings import reload_settings  # pylint: disable=import-outside-toplevel
        reload_settings()
    except ImportError: pass
    return ROOT


class ThreadLocalDict(__import__("collections.abc").abc.MutableMapping):
    """A dict whose contents belong to the current thread: each concurrent task gets its own working state."""
    def __init__(self): self._tl = threading.local()
    def _d(self):
        d = getattr(self._tl, "d", None)
        if d is None: d = self._tl.d = {}
        return d
    def __getitem__(self, k): return self._d()[k]
    def __setitem__(self, k, v): self._d()[k] = v
    def __delitem__(self, k): del self._d()[k]
    def __iter__(self): return iter(self._d())
    def __len__(self): return len(self._d())
    def __repr__(self): return repr(self._d())


class ThreadLocalSet(__import__("collections.abc").abc.MutableSet):
    """A set whose contents belong to the current thread."""
    def __init__(self): self._tl = threading.local()
    def _s(self):
        s = getattr(self._tl, "s", None)
        if s is None: s = self._tl.s = set()
        return s
    def __contains__(self, x): return x in self._s()
    def __iter__(self): return iter(self._s())
    def __len__(self): return len(self._s())
    def add(self, value): self._s().add(value)
    def discard(self, value): self._s().discard(value)
    def clear(self): self._s().clear()
