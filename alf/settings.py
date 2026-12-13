"""Settings: global ~/.alf/settings.json, workspace <workspace>/.alf/settings.json (overrides global), models and tokens."""
import getpass, json, os, re, shlex, sys
from pathlib import Path
from . import core
from .core import CFG, client

SCALARS = {"max_steps": "int", "ctx_chars": "int", "speak": "bool", "cognition": "bool", "auto_skill": "bool"}
IMAGE_KEYS = {"backend": "image_backend", "url": "image_url", "model": "image_model", "key": "image_key"}
_BASE, _STATE = {}, {"pinned": None, "warned": set()}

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
    tmp = f.with_name(f.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600); os.replace(tmp, f)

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
def merged():
    g, w = read_layer("global"), read_layer("workspace")
    out = deep_merge({k: v for k, v in g.items() if k != "models"}, {k: v for k, v in w.items() if k != "models"})
    out["models"] = merge_models(g.get("models"), w.get("models"))
    return out

# ---------------------------------------------------------------- applying
def _is_local(url): return bool(re.match(r"^https?://(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(:|/|$)", str(url)))
def _activate(name, models):
    e = models.get(name) or {}
    base_url, token = e.get("base_url") or _BASE["base_url"], resolve_secret(e.get("token", ""))
    if e.get("_warn"): _warn(f"model {name}: {e['_warn']}")
    if str(e.get("token", "")).startswith("env:") and not token: _warn(f"model {name}: environment variable {str(e['token'])[4:]} is not set")
    CFG["model"], CFG["base_url"], CFG["api_key"] = name, base_url, token
    if hasattr(client, "configure") and (client.base_url, client.api_key) != (base_url, token): client.configure(base_url, token)
def reload_settings():
    """Recompute CFG: built-in/env defaults < global file < workspace file < /model choice made in this session."""
    if not _BASE: _BASE.update({"model": CFG["model"], "base_url": CFG["base_url"], **{v: CFG.get(v) for v in IMAGE_KEYS.values()}, **{k: CFG.get(k) for k in SCALARS}})
    for k, v in _BASE.items(): CFG[k] = v
    s = merged()
    for k, typ in SCALARS.items():
        if k in s:
            try: CFG[k] = (str(s[k]).lower() in ("1", "true", "yes", "on")) if typ == "bool" else int(s[k])
            except Exception: _warn(f"setting {k}: bad value {s[k]!r}")
    img = s.get("image") if isinstance(s.get("image"), dict) else {}
    for k, ck in IMAGE_KEYS.items():
        if k in img: CFG[ck] = resolve_secret(img[k]) if k == "key" else str(img[k])
    _activate(_STATE["pinned"] or s.get("default_model") or _BASE["model"], s["models"])
    return s

# ---------------------------------------------------------------- models
def mask(tok):
    t = resolve_secret(tok)
    if str(tok).startswith("env:"): return f"{tok} ({'set' if t else 'NOT SET'})"
    if not t or t == "none": return "none"
    return ("…" + t[-4:]) if len(t) > 8 else "set"
def _ask_token(name, url):
    if not sys.stdin.isatty(): return None
    hint = "Enter = none, for a local server" if _is_local(url) else "Enter = none; or env:VARIABLE_NAME"
    t = getpass.getpass(f"      token for '{name}' at {url} ({hint}): ").strip()
    return t or "none"
def _save_model(name, base_url, token, layer):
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
    known = name in models or name == _BASE.get("model")
    if not known:
        if interactive and sys.stdin.isatty():
            print(f"   '{name}' is a new model: it needs a server URL and a token.")
            url = input(f"      base URL [{CFG['base_url']}]: ").strip() or CFG["base_url"]
            where = (input("      save in: global (g) or this workspace (w)? [g] ").strip().lower() or "g")
            _save_model(name, url, _ask_token(name, url) or "none", "workspace" if where.startswith("w") else "global")
        else: print(f"   note: '{name}' is not in the settings; using the current server and token for this session only")
    else:
        e = models.get(name)
        if e and not e.get("token") and not _is_local(e.get("base_url") or CFG["base_url"]) and interactive and sys.stdin.isatty():
            t = _ask_token(name, e.get("base_url") or CFG["base_url"])
            if t: _save_model(name, None, t, "workspace" if e.get("_src") == "workspace" else "global")
    _STATE["pinned"] = name; reload_settings()
    print(f"model: {CFG['model']}   server: {CFG['base_url']}   token: {mask(CFG.get('api_key') or 'none')}"); _check(name)
def use_model_cli(name): switch_model(name, interactive=sys.stdin.isatty())

def _layer_of(args, default="global"): return "workspace" if "--workspace" in args else default
def _list_models():
    s = merged(); models = dict(s["models"])
    if _BASE.get("model") and _BASE["model"] not in models: models[_BASE["model"]] = {"base_url": _BASE["base_url"], "token": "", "_src": "built-in default"}
    print("models (● = active):")
    for n, e in models.items():
        print(f"  {'●' if n == CFG['model'] else ' '} {n:<28} {e.get('base_url') or _BASE['base_url']:<36} token: {mask(e.get('token', '')):<22} [{e.get('_src', '?')}]")
    try:
        extra = [m.id for m in client.models.list().data if m.id not in models]
        if extra: print("  on the server, not in settings: " + ", ".join(extra[:12]) + (" ..." if len(extra) > 12 else ""))
    except Exception: pass
    print(f"  default: {s.get('default_model') or _BASE['model']}   files: global {layer_file('global')} ({'found' if layer_file('global').is_file() else 'none'}), "
          f"workspace {layer_file('workspace')} ({'found' if layer_file('workspace').is_file() else 'none'})")
    print("  /model <name> | add <name> [--url U] [--token T|env:VAR] [--workspace] | token <name> [value] | default <name> | remove <name> [--workspace]")

def _model_command(line):
    try: parts = shlex.split(line)
    except ValueError as e: print("❌", e); return
    args = parts[2:]; sub = next(iter(parts[1:2]), "")
    name = next(iter(args[:1]), "")
    opt = lambda flag: next(iter(args[args.index(flag) + 1:args.index(flag) + 2]), None) if flag in args else None
    if not sub or sub == "list": return _list_models()
    if sub == "add":
        if not name: return print("usage: /model add <name> [--url URL] [--token TOKEN|env:VAR] [--workspace]")
        url = opt("--url") or CFG["base_url"]; tok = opt("--token"); tok = tok if tok is not None else (_ask_token(name, url) or "none")
        _save_model(name, url, tok, _layer_of(args)); return switch_model(name, interactive=False)
    if sub == "token":
        if not name: return print("usage: /model token <name> [value|env:VAR]")
        e = merged()["models"].get(name)
        if not e: return print(f"no such model '{name}'; use /model add")
        val = next(iter(args[1:2]), None) or _ask_token(name, e.get("base_url") or CFG["base_url"])
        if val is None: return print("no token given")
        _save_model(name, None, val, _layer_of(args, "workspace" if e.get("_src") == "workspace" else "global")); reload_settings(); return None
    if sub == "default":
        data = read_layer(_layer_of(args)); data["default_model"] = name; write_layer(_layer_of(args), data); return print(f"default model: {name} ({_layer_of(args)})")
    if sub == "remove":
        layer = _layer_of(args); data = read_layer(layer)
        if isinstance(data.get("models"), dict) and data["models"].pop(name, None) is not None: write_layer(layer, data); _STATE["pinned"] = None if _STATE["pinned"] == name else _STATE["pinned"]; reload_settings(); return print(f"removed '{name}' from the {layer} settings")
        return print(f"'{name}' is not in the {layer} settings")
    switch_model(sub)           # /model <name>

def _masked(o):
    if isinstance(o, dict): return {k: (mask(v) if k in ("token", "key") else _masked(v)) for k, v in o.items()}
    return o
def _settings_command(line):
    try: parts = shlex.split(line)
    except ValueError as e: print("❌", e); return
    sub = next(iter(parts[1:2]), ""); args = parts[2:]; layer = _layer_of(args); args = [a for a in args if a != "--workspace"]
    if sub in ("", "show"):
        print(f"global:    {layer_file('global')} ({'found' if layer_file('global').is_file() else 'none'})\nworkspace: {layer_file('workspace')} ({'found' if layer_file('workspace').is_file() else 'none'})  - overrides global")
        return print(json.dumps(_masked({k: v for k, v in reload_settings().items()}), indent=2, ensure_ascii=False))
    if sub == "reload": reload_settings(); return print("settings reloaded")
    if sub in ("set", "unset"):
        key = next(iter(args[:1]), "")
        if not key or (sub == "set" and len(args) < 2): return print("usage: /settings set <key> <value> [--workspace]   |   /settings unset <key> [--workspace]")
        if key.split(".").pop(0) == "models": return print("use /model add, /model token and /model remove for models")
        data = read_layer(layer); keys = key.split("."); last = keys.pop(); cur = data
        for k in keys:
            if not isinstance(cur.get(k), dict): cur[k] = {}
            cur = cur[k]
        if sub == "unset": cur.pop(last, None)
        else:
            raw = " ".join(args[1:])
            try: cur[last] = json.loads(raw)
            except Exception: cur[last] = raw
        write_layer(layer, data); reload_settings(); return print(f"{sub} {key} in the {layer} settings")
    print("usage: /settings [show|reload]  |  /settings set <key> <value> [--workspace]  |  /settings unset <key> [--workspace]")

def handle_command(line):
    if line in ("/model", "/models") or line.startswith("/model "): _model_command(line if line.startswith("/model") else "/model"); return True
    if line == "/settings" or line.startswith("/settings "): _settings_command(line); return True
    return False
def summary():
    g, w = layer_file("global"), layer_file("workspace")
    home = str(Path.home())
    return f"global {str(g).replace(home, '~', 1)} {'✓' if g.is_file() else '–'}   workspace .alf/settings.json {'✓' if w.is_file() else '–'}"
