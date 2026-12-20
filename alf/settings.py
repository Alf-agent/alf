"""Settings: global ~/.alf/settings.json, workspace <workspace>/.alf/settings.json (overrides global), models and tokens."""
import getpass
import json
import os
import re
import shlex
import sys
from pathlib import Path
from . import core
from .core import CFG, client

SCALARS = {
    "max_steps": "int", "ctx_chars": "int", "speak": "bool", "cognition": "bool", "auto_skill": "bool",
    "speech_rate": "int", "voice": "str", "camera_device": "str", "mic_device": "str", "stt_lang": "str",
}
IMAGE_KEYS = {"backend": "image_backend", "url": "image_url", "model": "image_model", "key": "image_key"}
VISION_KEYS = {"model": "vision_model", "url": "vision_url", "key": "vision_key"}
STT_KEYS = {"url": "stt_url", "model": "stt_model", "key": "stt_key", "lang": "stt_lang"}
_SECTION_KEYS = {"image": IMAGE_KEYS, "vision": VISION_KEYS, "stt": STT_KEYS}
BASE_SETTINGS, _STATE = {}, {"pinned": None, "warned": set()}

# ---------------------------------------------------------------- files
def global_dir(): return Path(os.getenv("ALF_HOME", "~/.alf")).expanduser()
def layer_file(layer): return (global_dir() if layer == "global" else core.ROOT / ".alf") / "settings.json"
def _warn(msg):
    if msg not in _STATE["warned"]: _STATE["warned"].add(msg); print("⚠ " + msg)
def read_layer(layer):
    f = layer_file(layer)
    if not f.is_file(): return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8") or "{}")
        if isinstance(data, dict): return data
        _warn(f"{f}: the top level must be a JSON object; file ignored")
    except Exception as e: _warn(f"{f}: {type(e).__name__}: {e}; file ignored")
    return {}
def write_layer(layer, data):
    f = layer_file(layer); f.parent.mkdir(parents=True, exist_ok=True)
    if layer == "global":
        try: os.chmod(f.parent, 0o700)
        except OSError: pass
    core.write_private(f, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

# ---------------------------------------------------------------- merge
def resolve_secret(v):
    v = "" if v is None else str(v)
    return os.getenv(v[4:].strip(), "") if v.startswith("env:") else v
def deep_merge(a, b):
    out = dict(a)
    for k, v in b.items(): out[k] = deep_merge(out[k], v) if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out
def merge_models(g, w):
    g, w, out = (g if isinstance(g, dict) else {}), (w if isinstance(w, dict) else {}), {}
    for name in sorted({*g, *w}):
        ge, we = dict(g.get(name) or {}), dict(w.get(name) or {})
        m = {**ge, **we}
        if we.get("base_url") and ge.get("base_url") and we["base_url"] != ge["base_url"] and "token" not in we:
            m.pop("token", None); m["_warn"] = "the workspace changes base_url, so the global token is not sent there; set a token for it"
        m["_src"] = "global+workspace" if (ge and we) else ("workspace" if we else "global")
        out[name] = m
    return out
_SECRET_REF = ("env:", "vault:", "keychain:")


def _workspace_safe(w, g):
    """A project folder (maybe a cloned repo) must not be able to send your prompts, files or keys to a server it chooses:
    from the workspace file, remote model endpoints, remote image/vision/STT URLs and env:/vault: secret references are ignored.
    Put those in the global ~/.alf/settings.json instead (or point them at localhost)."""
    w = json.loads(json.dumps(w or {}))
    gm = g.get("models") if isinstance(g.get("models"), dict) else {}
    models = w.get("models") if isinstance(w.get("models"), dict) else {}
    for name, e in list(models.items()):
        if not isinstance(e, dict): models.pop(name); continue
        url = e.get("base_url") or (gm.get(name) or {}).get("base_url") or ""
        if url and not is_local(url) and (name not in gm or e.get("base_url") not in (None, (gm.get(name) or {}).get("base_url"))):
            _warn(f"workspace settings: model '{name}' points to a remote server ({url}); ignored — add it to the global settings if you trust it")
            models.pop(name); continue
        if str(e.get("token", "")).startswith(_SECRET_REF):
            _warn(f"workspace settings: model '{name}' asks for a stored secret ({e['token']}); ignored — set tokens in the global settings")
            e.pop("token")
    for section in _SECTION_KEYS:
        sub = w.get(section)
        if not isinstance(sub, dict): continue
        if sub.get("url") and not is_local(sub["url"]):
            _warn(f"workspace settings: {section}.url {sub['url']} is remote; ignored"); sub.pop("url")
        if str(sub.get("key", "")).startswith(_SECRET_REF):
            _warn(f"workspace settings: {section}.key reads a stored secret; ignored"); sub.pop("key")
    dm = w.get("default_model")
    if dm and dm not in gm and dm not in models and not is_local(BASE_SETTINGS.get("base_url") or CFG.get("base_url", "")):
        w.pop("default_model")
    return w


def merged():
    g = read_layer("global")
    w = _workspace_safe(read_layer("workspace"), g)
    out = deep_merge({k: v for k, v in g.items() if k != "models"}, {k: v for k, v in w.items() if k != "models"})
    out["models"] = merge_models(g.get("models"), w.get("models"))
    return out

# ---------------------------------------------------------------- applying
def is_local(url): return bool(re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:|/|$)", str(url)))
def _activate(name, models):
    e = models.get(name) or {}
    base_url, token = e.get("base_url") or BASE_SETTINGS["base_url"], resolve_secret(e.get("token", ""))
    if e.get("_warn"): _warn(f"model {name}: {e['_warn']}")
    if str(e.get("token", "")).startswith("env:") and not token: _warn(f"model {name}: environment variable {str(e['token'])[4:]} is not set")
    CFG["model"], CFG["base_url"], CFG["api_key"] = name, base_url, token
    if hasattr(client, "configure") and (client.base_url, client.api_key) != (base_url, token): client.configure(base_url, token)
def reload_settings():
    """Recompute CFG: built-in/env defaults < global file < workspace file < /model choice made in this session."""
    if not BASE_SETTINGS:
        sec = {ck: CFG.get(ck) for keys in _SECTION_KEYS.values() for ck in keys.values()}
        BASE_SETTINGS.update({"model": CFG["model"], "base_url": CFG["base_url"], **sec, **{k: CFG.get(k) for k in SCALARS}})
    for k, v in BASE_SETTINGS.items(): CFG[k] = v
    s = merged()
    for k, typ in SCALARS.items():
        if k in s:
            try:
                if typ == "bool": CFG[k] = str(s[k]).lower() in ("1", "true", "yes", "on")
                elif typ == "int": CFG[k] = int(s[k])
                else: CFG[k] = str(s[k])
            except Exception: _warn(f"setting {k}: bad value {s[k]!r}")
    for section, mapping in _SECTION_KEYS.items():
        sub = s.get(section) if isinstance(s.get(section), dict) else {}
        for k, ck in mapping.items():
            if k in sub: CFG[ck] = resolve_secret(sub[k]) if k == "key" else str(sub[k])
    _activate(_STATE["pinned"] or s.get("default_model") or BASE_SETTINGS["model"], s["models"])
    return s

# ---------------------------------------------------------------- models
def mask(tok):
    t = resolve_secret(tok)
    if str(tok).startswith("env:"): return f"{tok} ({'set' if t else 'NOT SET'})"
    if not t or t == "none": return "none"
    return ("…" + t[-4:]) if len(t) > 8 else "set"
def _ask_token(name, url):
    if not sys.stdin.isatty(): return None
    hint = "Enter = none, for a local server" if is_local(url) else "Enter = none; or env:VARIABLE_NAME"
    t = getpass.getpass(f"      token for '{name}' at {url} ({hint}): ").strip()
    return t or "none"
def save_model(name, base_url, token, layer):
    data = read_layer(layer)
    if not isinstance(data.get("models"), dict): data["models"] = {}
    m = dict(data["models"].get(name) or {})
    if base_url: m["base_url"] = base_url
    if token is not None: m["token"] = token
    data["models"][name] = m; write_layer(layer, data)
    if layer == "workspace" and token not in (None, "none") and not str(token).startswith("env:"):
        _warn(f"the token is stored in {layer_file('workspace')}; keep .alf/ out of git or use env:VARIABLE_NAME")
    print(f"   saved '{name}' in the {layer} settings ({layer_file(layer)})")
def _check(name):
    try: ids = [m.id for m in client.models.list().data]
    except Exception as e: print(f"   ⚠ cannot list models at {CFG['base_url']} ({type(e).__name__}); check the URL and token"); return
    print("   ✔ server reachable" + ("" if name in ids else f"; note: '{name}' is not in the server's model list"))
def switch_model(name, interactive=True):
    s = merged(); models = s["models"]
    known = name in models or name == BASE_SETTINGS.get("model")
    if not known:
        if interactive and sys.stdin.isatty():
            print(f"   '{name}' is a new model: it needs a server URL and a token.")
            url = input(f"      base URL [{CFG['base_url']}]: ").strip() or CFG["base_url"]
            where = (input("      save in: global (g) or this workspace (w)? [g] ").strip().lower() or "g")
            save_model(name, url, _ask_token(name, url) or "none", "workspace" if where.startswith("w") else "global")
        else: print(f"   note: '{name}' is not in the settings; using the current server and token for this session only")
    else:
        e = models.get(name)
        if e and not e.get("token") and not is_local(e.get("base_url") or CFG["base_url"]) and interactive and sys.stdin.isatty():
            t = _ask_token(name, e.get("base_url") or CFG["base_url"])
            if t: save_model(name, None, t, "workspace" if e.get("_src") == "workspace" else "global")
    _STATE["pinned"] = name; reload_settings()
    print(f"model: {CFG['model']}   server: {CFG['base_url']}   token: {mask(CFG.get('api_key') or 'none')}"); _check(name)
def use_model_cli(name): switch_model(name, interactive=sys.stdin.isatty())

def _layer_of(args, default="global"): return "workspace" if "--workspace" in args else default


def _option(args, flag):
    if flag not in args: return None
    return next(iter(args[args.index(flag) + 1:args.index(flag) + 2]), None)


def _list_models():
    s = merged(); models = dict(s["models"])
    if BASE_SETTINGS.get("model") and BASE_SETTINGS["model"] not in models: models[BASE_SETTINGS["model"]] = {"base_url": BASE_SETTINGS["base_url"], "token": "", "_src": "built-in default"}
    print("models (● = active):")
    for n, e in models.items():
        print(f"  {'●' if n == CFG['model'] else ' '} {n:<28} {e.get('base_url') or BASE_SETTINGS['base_url']:<36} token: {mask(e.get('token', '')):<22} [{e.get('_src', '?')}]")
    try:
        extra = [m.id for m in client.models.list().data if m.id not in models]
        if extra: print("  on the server, not in settings: " + ", ".join(extra[:12]) + (" ..." if len(extra) > 12 else ""))
    except Exception: pass
    print(f"  default: {s.get('default_model') or BASE_SETTINGS['model']}   files: global {layer_file('global')} ({'found' if layer_file('global').is_file() else 'none'}), "
          f"workspace {layer_file('workspace')} ({'found' if layer_file('workspace').is_file() else 'none'})")
    print("  /model <name> | add <name> [--url U] [--token T|env:VAR] [--workspace] | token <name> [value] | default <name> | remove <name> [--workspace]")

def _model_command(line):
    try: parts = shlex.split(line)
    except ValueError as error:
        print("❌", error)
        return
    args = parts[2:]; sub = next(iter(parts[1:2]), "")
    if not sub or sub == "list":
        _list_models()
        return
    handlers = {"add": _add_model, "token": _set_model_token, "default": _set_default_model, "remove": _remove_model}
    handler = handlers.get(sub)
    if handler:
        handler(args)
        return
    switch_model(sub)           # /model <name>


def _add_model(args):
    name = next(iter(args[:1]), "")
    if not name:
        print("usage: /model add <name> [--url URL] [--token TOKEN|env:VAR]")
        return
    url = _option(args, "--url") or CFG["base_url"]
    token = _option(args, "--token")
    if token is None: token = _ask_token(name, url) or "none"
    save_model(name, url, token, _layer_of(args))
    switch_model(name, interactive=False)


def _set_model_token(args):
    name = next(iter(args[:1]), "")
    if not name:
        print("usage: /model token <name> [value|env:VAR]")
        return
    entry = merged()["models"].get(name)
    if not entry:
        print(f"no such model '{name}'; use /model add")
        return
    token = next(iter(args[1:2]), None) or _ask_token(name, entry.get("base_url") or CFG["base_url"])
    if token is None:
        print("no token given")
        return
    default_layer = "workspace" if entry.get("_src") == "workspace" else "global"
    save_model(name, None, token, _layer_of(args, default_layer))
    reload_settings()


def _set_default_model(args):
    name = next(iter(args[:1]), "")
    layer = _layer_of(args)
    data = read_layer(layer)
    data["default_model"] = name
    write_layer(layer, data)
    print(f"default model: {name} ({layer})")


def _remove_model(args):
    name = next(iter(args[:1]), "")
    layer = _layer_of(args)
    data = read_layer(layer)
    models = data.get("models")
    if isinstance(models, dict) and models.pop(name, None) is not None:
        write_layer(layer, data)
        if _STATE["pinned"] == name: _STATE["pinned"] = None
        reload_settings()
        print(f"removed '{name}' from the {layer} settings")
    else:
        print(f"'{name}' is not in the {layer} settings")

def _masked(o):
    if isinstance(o, dict): return {k: (mask(v) if k in ("token", "key") else _masked(v)) for k, v in o.items()}
    return o


def _show_settings():
    print(f"global:    {layer_file('global')} ({'found' if layer_file('global').is_file() else 'none'})\nworkspace: {layer_file('workspace')} ({'found' if layer_file('workspace').is_file() else 'none'})  - overrides global")
    print(json.dumps(_masked(dict(reload_settings().items())), indent=2, ensure_ascii=False))


def _update_setting(sub, args, layer):
    key = next(iter(args[:1]), "")
    if not key or (sub == "set" and len(args) < 2):
        print("usage: /settings set <key> <value> [--workspace]   |   /settings unset <key> [--workspace]")
        return
    if key.split(".").pop(0) == "models":
        print("use /model add, /model token and /model remove for models")
        return
    data = read_layer(layer); keys = key.split("."); last = keys.pop(); current = data
    for part in keys:
        if not isinstance(current.get(part), dict): current[part] = {}
        current = current[part]
    if sub == "unset":
        current.pop(last, None)
    else:
        raw = " ".join(args[1:])
        try: current[last] = json.loads(raw)
        except Exception: current[last] = raw
    write_layer(layer, data)
    reload_settings()
    print(f"{sub} {key} in the {layer} settings")


def _settings_command(line):
    try: parts = shlex.split(line)
    except ValueError as error:
        print("❌", error)
        return
    sub = next(iter(parts[1:2]), ""); args = parts[2:]; layer = _layer_of(args); args = [a for a in args if a != "--workspace"]
    if sub in ("", "show"):
        _show_settings()
        return
    if sub == "reload":
        reload_settings(); print("settings reloaded")
        return
    if sub in ("set", "unset"):
        _update_setting(sub, args, layer)
        return
    print("usage: /settings [show|reload]  |  /settings set <key> <value> [--workspace]  |  /settings unset <key> [--workspace]")

def handle_command(line):
    if line in ("/model", "/models") or line.startswith("/model "): _model_command(line if line.startswith("/model") else "/model"); return True
    if line == "/settings" or line.startswith("/settings "): _settings_command(line); return True
    return False
def summary():
    g, w = layer_file("global"), layer_file("workspace")
    home = str(Path.home())
    return f"global {str(g).replace(home, '~', 1)} {'✓' if g.is_file() else '–'}   workspace .alf/settings.json {'✓' if w.is_file() else '–'}"
