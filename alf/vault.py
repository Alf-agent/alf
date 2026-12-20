"""Secrets vault and guard rails: keychain/file storage, references (env:NAME, vault:NAME), redaction before every model call, protected paths."""
import getpass
import json
import os
import threading
from pathlib import Path
from . import core, models, runner, settings

try:
    import keyring
except ImportError:  # pragma: no cover
    keyring = None

HOME = settings.global_dir()
FILE = HOME / "vault.json"
SERVICE = "alf"
COMMANDS = core.__dict__.setdefault("COMMANDS", {})
_lock = threading.RLock()
_transient = set()          # short-lived values (OAuth access tokens) that must never reach a model
REF_PREFIXES = ("env:", "vault:", "keychain:")


# ---------------------------------------------------------------- storage
def _keyring():
    if keyring is None:
        return None
    try:
        name = (type(keyring.get_keyring()).__module__ + type(keyring.get_keyring()).__name__).lower()
        return None if "fail" in name or "null" in name else keyring
    except Exception:
        return None

def _read():
    try: return json.loads(FILE.read_text(encoding="utf-8"))
    except Exception: return {}

def _write(d):
    HOME.mkdir(parents=True, exist_ok=True)
    try: os.chmod(HOME, 0o700)
    except OSError: pass
    core.write_private(FILE, json.dumps(d, indent=2))

def backend(): return "OS keychain (keyring)" if _keyring() else f"file {FILE} (mode 600, not encrypted; pip install keyring to use the OS keychain)"

def migrate_to_keyring():
    """Move any legacy plaintext secrets from vault.json into the OS keychain when keyring is active."""
    with _lock:
        kr = _keyring()
        if not kr or not FILE.is_file():
            return 0
        d = _read()
        vals = d.get("values")
        if not isinstance(vals, dict) or not vals:
            return 0
        moved = 0
        d.setdefault("names", [])
        for name, value in list(vals.items()):
            try:
                kr.set_password(SERVICE, name, value)
                if name not in d["names"]:
                    d["names"].append(name)
                vals.pop(name, None)
                moved += 1
            except Exception:
                pass
        if moved:
            if not vals:
                d.pop("values", None)
            _write(d)
        return moved


def set_secret(name, value):
    with _lock:
        migrate_to_keyring()
        d, kr = _read(), _keyring()
        d.setdefault("names", [])
        if name not in d["names"]: d["names"].append(name)
        if kr: kr.set_password(SERVICE, name, value); d.get("values", {}).pop(name, None)
        else: d.setdefault("values", {})[name] = value
        _write(d)

def get_secret(name):
    with _lock:
        kr = _keyring()
        if kr:
            migrate_to_keyring()
            try:
                v = kr.get_password(SERVICE, name)
                if v is not None: return v
            except Exception: pass
        return _read().get("values", {}).get(name)

def delete_secret(name):
    with _lock:
        d, kr = _read(), _keyring()
        if name in d.get("names", []): d["names"].remove(name)
        d.get("values", {}).pop(name, None)
        if kr:
            try: kr.delete_password(SERVICE, name)
            except Exception: pass
        _write(d)

def names(): return sorted(_read().get("names", []))


# ---------------------------------------------------------------- references
def resolve(ref):
    """env:NAME -> environment variable; vault:NAME / keychain:NAME -> the vault; anything else is a literal value."""
    r = "" if ref is None else str(ref)
    if r.startswith("env:"): return os.getenv(r[4:].strip(), "")
    if r.startswith(("vault:", "keychain:")): return get_secret(r.split(":", 1)[1].strip()) or ""
    return r

def resolve_env(env): return {k: resolve(v) for k, v in (env or {}).items()}

def is_ref(v): return str(v).startswith(REF_PREFIXES)

_orig_resolve, _orig_mask = settings.resolve_secret, settings.mask
settings.resolve_secret = lambda v: resolve(v) if str(v).startswith(("vault:", "keychain:")) else _orig_resolve(v)
def _mask(tok):
    t = str(tok)
    return f"{t} ({'set' if resolve(t) else 'NOT SET'})" if t.startswith(("vault:", "keychain:")) else _orig_mask(tok)
settings.mask = _mask


# ---------------------------------------------------------------- redaction
def known_values():
    vals = set(_transient)
    try:
        d = _read()
        for n in d.get("names", []):
            v = get_secret(n)
            if v: vals.add(v)
        for e in settings.merged().get("models", {}).values():
            v = resolve(e.get("token", ""))
            if v and v != "none": vals.add(v)
    except Exception: pass
    return {v for v in vals if len(v) >= 4}        # short passwords / PINs too

def remember_transient(value):
    if value: _transient.add(value)

def redact(text, values=None):
    s = str(text)
    for v in sorted(values if values is not None else known_values(), key=len, reverse=True): s = s.replace(v, "[REDACTED]")
    return s

def _scrub(_agent, kw):
    """Runs before every model call (local or cloud): no stored secret can be in what the model receives."""
    vals = known_values()
    if not vals: return
    for m in kw.get("messages", []):
        c = m.get("content")
        if isinstance(c, str) and any(v in c for v in vals): m["content"] = redact(c, vals)
        for tc in m.get("tool_calls") or []:
            a = tc.get("function", {}).get("arguments")
            if isinstance(a, str) and any(v in a for v in vals): tc["function"]["arguments"] = redact(a, vals)
models.PRE_CALL.append(_scrub)


# ---------------------------------------------------------------- protected paths
def protected():
    h = Path.home()
    roots = [settings.global_dir(), h / ".ssh", h / ".aws", h / ".gnupg", h / ".config" / "gcloud", h / "Library" / "Keychains", core.ROOT / ".alf"]
    try: roots += [Path(p).expanduser() for p in settings.merged().get("protected_paths", [])]
    except Exception: pass
    return [r.resolve() for r in roots]

def _inside(p, roots): return any(p == r or r in p.parents for r in roots)

_PATH_ARGS = ("path", "src", "dst", "dest", "dest_dir", "out", "output", "out_dir", "audio", "video", "spec_file", "cwd", "file", "images",
              "audios", "files", "workdir", "folder", "dir")

def check_tool_call(name, args):
    roots = protected()
    for k in _PATH_ARGS:
        v = args.get(k)
        for item in (v if isinstance(v, list) else [v]):
            if isinstance(item, str) and item:
                try: p = core.safe(item)
                except Exception: continue
                if _inside(p, roots): raise PermissionError(f"{item} is protected (it may hold credentials). Alf's tools may not read or change it")
    if name == "run_command":
        cmd = str(args.get("command", ""))
        for r in roots:
            rel = str(r).replace(str(Path.home()), "").lstrip("/")
            forms = {str(r), "~/" + rel, "$HOME/" + rel, "${HOME}/" + rel, f"~{Path.home().name}/" + rel}
            if any(f in cmd for f in forms): raise PermissionError("this command touches a protected folder (credentials). It is blocked")

_orig_ui_tool = runner.ui_tool
def _ui_tool(indent, agent, name, args):
    check_tool_call(name, args)
    return _orig_ui_tool(indent, agent, name, args)
runner.ui_tool = _ui_tool


# ---------------------------------------------------------------- /vault
def secret_prompt(prompt):
    try: return getpass.getpass(prompt).strip()
    except Exception: return input(prompt).strip()

def _vault_cmd(arg):
    sub, _, name = arg.partition(" "); name = name.strip()
    if sub == "set" and name:
        v = secret_prompt(f"   value for '{name}' (hidden): ")
        if v: set_secret(name, v); print(f"   saved '{name}' in the {backend()}. Use it as  vault:{name}")
        else: print("   nothing saved")
    elif sub == "remove" and name: delete_secret(name); print("removed", name)
    elif sub == "migrate":
        moved = migrate_to_keyring()
        print(f"migrated {moved} secret(s) into {backend()}")
    elif sub in ("", "list"):
        moved = migrate_to_keyring()
        if moved: print(f"   migrated {moved} legacy secret(s) into {backend()}")
        print("stored in the " + backend())
        for n in names(): print("  vault:" + n)
        if not names(): print("  (empty)  add one with: /vault set <name>")
    else: print("usage: /vault | /vault set <name> | /vault remove <name> | /vault migrate      (values are never shown)")
COMMANDS["/vault"] = _vault_cmd
