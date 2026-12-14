"""Shared state: config, LLM client, workspace root, tool registry."""
import json
import os
import sys
from openai import OpenAI
from pathlib import Path

CFG = {
    "base_url": os.getenv("AGENT_BASE_URL", "http://localhost:11434/v1"),
    "model": os.getenv("AGENT_MODEL", "qwen3:8b"),
    "yes": False,
    "max_steps": 25,
    "speak": False,
    "image_backend": os.getenv("IMAGE_BACKEND", "a1111"),      # a1111 | openai
    "image_url": os.getenv("IMAGE_URL", "http://127.0.0.1:7860"),
    "image_model": os.getenv("IMAGE_MODEL", ""),
    "image_key": os.getenv("IMAGE_API_KEY", "none"),
}

class _Client:
    """Proxy so every module keeps using `client` while /model can swap the real connection."""
    def __init__(self, base_url, api_key): self.configure(base_url, api_key)
    def configure(self, base_url, api_key):
        self._c = OpenAI(base_url=base_url, api_key=api_key or "local"); self.base_url, self.api_key = base_url, api_key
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


def confirm(msg):
    print(f"      {msg}")
    return CFG["yes"] or input("      allow? [y/N] ").strip().lower() == "y"


def as_list(v):
    if isinstance(v, list): return v
    try: return json.loads(v)
    except Exception: return [x.strip() for x in str(v).split(",") if x.strip()]


def confirm(msg):
    from .cognition import Panel, Text, UI, _RICH
    from .cognition import _emit, ui_input
    if CFG["yes"]: _emit(("  ✓ auto-approved: ", "grey50"), (str(msg), "grey62")); return True
    if _RICH: UI.print(Panel(Text(str(msg)), title="Allow?", border_style="yellow", expand=False))
    else: print("      " + str(msg))
    return ui_input("  allow? [y/N] ").strip().lower() == "y"

def set_root(path):
    """Change the workspace root everywhere (every module keeps its own copy of ROOT)."""
    global ROOT
    ROOT = Path(path).expanduser().resolve(); ROOT.mkdir(parents=True, exist_ok=True)
    prefix = __name__.rsplit(".", 1).pop(0) + "."
    for name, mod in list(sys.modules.items()):
        if name.startswith(prefix) and hasattr(mod, "ROOT"): mod.ROOT = ROOT
    try:
        from .settings import reload_settings; reload_settings()
    except ImportError: pass
    return ROOT

