"""Give local Ollama models a context window big enough for Alf.

Alf sends ~8k tokens of instructions and tool descriptions with every request. Ollama loads models with a small
default window (often 4,096 tokens) and silently cuts the START of a longer prompt, so the model loses its
instructions and starts improvising (invented tool arguments, odd replies). Ollama's OpenAI-compatible endpoint,
which Alf uses, ignores a per-request context size, so the supported fix is a model variant with a bigger
`num_ctx`: same weights (no download, a few KB on disk), created once with permission, removable with `ollama rm`.
"""
import json
import os
import re
import subprocess
import urllib.request
from . import core
from .core import CFG

NEEDED = 8192          # below this the instructions do not fit
SUFFIX = "-alf"


def _root():
    base = str(CFG.get("base_url") or "")
    m = re.match(r"^(https?://[^/]+)", base)
    return m.group(1) if m else ""


def _api(path, payload=None, timeout=3):
    req = urllib.request.Request(_root() + path, data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="GET" if payload is None else "POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:     # local Ollama only (see is_ollama)
        return json.loads(r.read().decode() or "{}")


def is_ollama():
    root = _root()
    if not re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$", root): return False
    try: return "version" in _api("/api/version", timeout=2)
    except Exception: return False


def model_ctx(model):
    """The context the model is loaded with: its num_ctx parameter, else Ollama's default (OLLAMA_CONTEXT_LENGTH or 4096)."""
    info = _api("/api/show", {"model": model})
    m = re.search(r"^num_ctx\s+(\d+)", str(info.get("parameters") or ""), re.M)
    if m: return int(m.group(1))
    return int(os.getenv("OLLAMA_CONTEXT_LENGTH") or 4096)


def max_ctx(model):
    info = _api("/api/show", {"model": model}).get("model_info") or {}
    return next((int(v) for k, v in info.items() if k.endswith(".context_length")), 32768)


def target_ctx():
    want = int(CFG.get("ollama_num_ctx") or 0)
    if want: return want
    try: gb = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=2).stdout) / 2**30
    except Exception: gb = 16
    return 16384 if gb >= 15 else 12288


def variant_name(model):
    return model if model.endswith(SUFFIX) else (model + SUFFIX if ":" in model else model + ":latest" + SUFFIX)


def _exists(name):
    try: return any(m.get("name") == name or m.get("model") == name for m in _api("/api/tags").get("models", []))
    except Exception: return False


def ensure(model=None, ask=True):
    """Make Alf's model calls go to a variant with a big enough window. Returns a one-line status, or "" if nothing to do."""
    model = model or CFG.get("model") or ""
    if not model or not is_ollama(): return ""
    try:
        have = model_ctx(model)
        if have >= NEEDED: core.MODEL_ALIAS.pop(model, None); return ""
        name, ctx = variant_name(model), min(target_ctx(), max_ctx(model))
        if not _exists(name):
            q = (f"{model} runs with a {have:,}-token context, but Alf's instructions need about {NEEDED:,}, so Ollama cuts them off "
                 f"and the model improvises. Create '{name}' (same weights, no download, {ctx:,}-token context; remove any time with "
                 f"`ollama rm {name}`)?")
            if ask and not core.confirm(q): return f"⚠ {model} keeps its {have:,}-token context: answers may ignore Alf's instructions"
            _api("/api/create", {"model": name, "from": model, "parameters": {"num_ctx": ctx}, "stream": False}, timeout=120)
        core.MODEL_ALIAS[model] = name
        return f"✓ using {name} ({model} with a {ctx:,}-token context) so Alf's instructions fit"
    except Exception as e:
        return f"⚠ could not check {model}'s context window: {type(e).__name__}: {e}"
