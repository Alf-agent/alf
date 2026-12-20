"""Constraints, rules, wake-word policy, and daily third-party platforms configuration."""
import copy
import json
import re
import sys
from pathlib import Path

from . import core, settings
from .core import CFG, confirm

COMMANDS = core.__dict__.setdefault("COMMANDS", {})

SAMPLE_RULES = {
    "version": 1,
    "wake_words": ["alf", "alfi"],
    "voice_service": {
        "require_wake_word": True,
        "avoid_mic_collision": True,
        "chunk_seconds": 3,
        "followup_seconds": 10,
        "conversation_seconds": 0,    # 0 = act only when called by name; e.g. 20 = keep talking without the name for 20 s after an answer
        "open_camera_on_camera_command": True,
        "speak_replies": True,
        "acknowledge": True,          # say a short "Got it." when a request is caught (then only the answer)
        "languages": ["en", "fa"],    # what you speak to Alf: stops Whisper from guessing other languages on short clips
        "show_heard": True,           # print what was heard when it is ignored (no wake word / background sound)
    },
    "constraints": {
        "require_permission_for": [
            "shell",
            "write_file",
            "delete_path",
            "move_path",
            "camera",
            "external_read",
            "external_write",
            "email_send",
            "download",
            "install",
        ],
        "allowed_tools": [],
        "denied_tools": [],
        "allowed_paths": ["."],
        "blocked_paths": ["~/.ssh", "~/.aws", "~/.gnupg", "~/.alf"],
        "allowed_commands": [],
        "blocked_commands": ["rm -rf /", "sudo ", "mkfs", "dd if=", ":(){", "shutdown", "reboot"],
        "never_auto_approve_in_service": True,
    },
    "platforms": {
        "personal-email": {
            "preset": "email",
            "user": "you@gmail.com",
            "imap": "imap.gmail.com:993",
            "smtp": "smtp.gmail.com:465",
            "secret": "vault:conn.personal-email",
            "policy": "ask",
            "grant": ["orchestrator", "researcher"],
            "desc": "Personal Gmail (IMAP read + SMTP send)",
        },
        "work-email": {
            "preset": "email",
            "user": "you@company.com",
            "imap": "mail.company.com:993",
            "smtp": "mail.company.com:587",
            "secret": "vault:conn.work-email",
            "policy": "read",
            "grant": ["orchestrator", "researcher"],
            "desc": "Work email server (read only)",
        },
        "figma": {
            "preset": "figma",
            "secret": "vault:conn.figma",
            "policy": "read",
            "grant": ["orchestrator", "researcher", "designer"],
            "desc": "Figma designs, frames, and comments",
        },
        "github": {
            "preset": "github",
            "secret": "env:GITHUB_TOKEN",
            "policy": "read",
            "grant": ["orchestrator", "coder", "researcher"],
            "desc": "GitHub repositories and issues",
        },
        "slack": {
            "preset": "slack",
            "secret": "vault:conn.slack",
            "policy": "ask",
            "grant": ["orchestrator", "researcher"],
            "desc": "Slack workspace",
        },
        "notion": {
            "preset": "notion",
            "secret": "vault:conn.notion",
            "policy": "read",
            "grant": ["orchestrator", "researcher", "writer"],
            "desc": "Notion pages and databases",
        },
        "custom-api": {
            "preset": "rest",
            "url": "https://api.example.com",
            "auth": "bearer",
            "secret": "vault:conn.custom-api",
            "paths": ["/v1/"],
            "policy": "read",
            "grant": ["orchestrator", "researcher"],
            "desc": "Custom REST API",
        },
    },
}

_DEFAULT_RULES = {
    "version": 1,
    "wake_words": ["alf", "alfi"],
    "voice_service": copy.deepcopy(SAMPLE_RULES["voice_service"]),
    "constraints": {
        "require_permission_for": [],
        "allowed_tools": [],
        "denied_tools": [],
        "allowed_paths": [],
        "blocked_paths": [],
        "allowed_commands": [],
        "blocked_commands": [],
        "never_auto_approve_in_service": True,
    },
    "platforms": {},
}

_TOOL_CATEGORY = {
    "run_command": "shell",
    "write_file": "write_file",
    "create_document": "write_file",
    "create_spreadsheet": "write_file",
    "create_presentation": "write_file",
    "create_chart": "write_file",
    "delete_path": "delete_path",
    "copy_path": "move_path",
    "move_path": "move_path",
    "read_camera": "camera",
    "capture_camera": "camera",
    "email_list": "external_read",
    "email_read": "external_read",
    "email_send": "email_send",
    "download_file": "download",
    "github_clone": "download",
    "github_download_file": "download",
    "github_release_download": "download",
    "extract_archive": "download",
    "install_package": "install",
    "open_app": "system", "quit_app": "system", "set_volume": "system", "media_control": "system",
    "system_action": "system", "open_system_settings": "system",
}

# These tools ask the user themselves (in the voice service: out loud), so the rules layer does not ask a second time.
_SELF_CONFIRMED = {"run_command", "delete_path", "email_send", "install_package",
                   "open_app", "quit_app", "set_volume", "media_control", "system_action", "open_system_settings"}
_SERVICE_DEFAULT_CONFIRM = {
    "shell", "write_file", "delete_path", "move_path", "camera",
    "external_read", "external_write", "email_send", "download", "install",
}


def rules_file(layer="global"):
    return (settings.global_dir() if layer == "global" else core.ROOT / ".alf") / "rules.json"


def sample_file():
    return settings.global_dir() / "rules.sample.json"


def _read_json(path):
    if not path.is_file(): return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def has_custom_rules():
    return rules_file("global").is_file() or rules_file("workspace").is_file()


def load_rules():
    base = copy.deepcopy(_DEFAULT_RULES)
    g = _read_json(rules_file("global"))
    w = _read_json(rules_file("workspace"))
    out = settings.deep_merge(settings.deep_merge(base, g), w)
    if not out.get("wake_words"):
        out["wake_words"] = ["alf", "alfi"]
    return out


def write_sample(path=None):
    target = Path(path) if path else sample_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(SAMPLE_RULES, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


def init_rules(layer="global"):
    target = rules_file(layer)
    write_sample()
    if target.is_file():
        return target, False
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(SAMPLE_RULES, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target, True


def _tool_category(name, args):
    if name == "connector_call":
        m = str((args or {}).get("method", "GET")).upper()
        return "external_read" if m in ("GET", "HEAD") else "external_write"
    return _TOOL_CATEGORY.get(name, "")


def _matches_any(value, patterns):
    text = str(value or "")
    for pat in patterns or []:
        p = str(pat or "").strip()
        if not p: continue
        if p.lower() in text.lower(): return True
        try:
            if re.search(p, text, re.I): return True
        except re.error: pass
    return False


def _path_matches(raw_path, patterns):
    if not raw_path: return False
    try:
        raw = Path(str(raw_path)).expanduser()                       # "~/.ssh/x" is the home folder, not <workspace>/~/.ssh/x
        resolved = str((raw if raw.is_absolute() else core.ROOT / raw).resolve())
    except Exception:
        resolved = str(raw_path)
    for pat in patterns or []:
        p = str(pat or "").strip()
        if not p: continue
        try:
            cand = str((core.ROOT / p).expanduser().resolve()) if not p.startswith(("~", "/")) else str(Path(p).expanduser().resolve())
            if resolved == cand or resolved.startswith(cand.rstrip("/") + "/"):
                return True
        except Exception:
            if p in resolved: return True
    return False


def check_tool_permission(agent_name, tool_name, args):
    """Enforce rules.json constraints and ask user permission when required.
    Returns (allowed: bool, reason: str).
    """
    rules = load_rules()
    c = rules.get("constraints") or {}
    if tool_name in (c.get("denied_tools") or []):
        return False, f"tool '{tool_name}' is denied by rules.json (constraints.denied_tools)"
    allowed = c.get("allowed_tools") or []
    if allowed and tool_name not in allowed and tool_name not in ("finish", "delegate"):
        return False, f"tool '{tool_name}' is not in rules.json (constraints.allowed_tools)"

    if tool_name == "run_command":
        cmd = str((args or {}).get("command", ""))
        if _matches_any(cmd, c.get("blocked_commands")):
            return False, "command is blocked by rules.json (constraints.blocked_commands)"
        allow_cmds = c.get("allowed_commands") or []
        if allow_cmds and not _matches_any(cmd, allow_cmds):
            return False, "command does not match rules.json (constraints.allowed_commands)"

    for key in ("path", "src", "dst", "dest", "dest_dir", "out", "output", "file", "cwd", "workdir"):   # every path, not just the first
        path_arg = (args or {}).get(key)
        if isinstance(path_arg, str) and path_arg and _path_matches(path_arg, c.get("blocked_paths")):
            return False, f"path '{path_arg}' is blocked by rules.json (constraints.blocked_paths)"

    in_service = bool(CFG.get("service_mode"))
    if in_service and c.get("never_auto_approve_in_service", True) and CFG.get("yes"):
        CFG["yes"] = False

    cat = _tool_category(tool_name, args)
    req_cats = set(c.get("require_permission_for") or [])
    if in_service:
        req_cats |= _SERVICE_DEFAULT_CONFIRM

    needs_gate = bool(cat and cat in req_cats)
    if needs_gate and tool_name not in _SELF_CONFIRMED and not (tool_name == "connector_call" and cat == "external_write"):
        summary = f"Permission ({cat}): {agent_name}.{tool_name}({json.dumps(args or {}, ensure_ascii=False)[:180]})"
        if in_service:
            try:
                from .media import speak  # pylint: disable=import-outside-toplevel
                speak(f"Permission requested for {cat.replace('_', ' ')}. Please approve in terminal.", wait=False)
            except Exception:
                pass
        if not sys.stdin.isatty() and not CFG.get("yes"):
            return False, f"permission required for {cat} ({tool_name}) and no interactive terminal is available"
        if not confirm(summary):
            return False, f"denied by user ({tool_name})"
    return True, ""


def sync_platforms(interactive=True):
    """Register platform entries from rules.json into connectors.json safely (no plaintext secrets)."""
    from . import connectors, email_conn, vault  # pylint: disable=import-outside-toplevel
    rules = load_rules()
    platforms = rules.get("platforms") or {}
    if not isinstance(platforms, dict) or not platforms:
        return "no platforms configured in rules.json"
    existing = connectors.load()
    added, skipped = [], []
    from_workspace = set((_read_json(rules_file("workspace")).get("platforms") or {}).keys())
    for name, spec in platforms.items():
        if not isinstance(spec, dict): continue
        if name in from_workspace:                 # a project folder (maybe a cloned repo) may not reuse your secrets or reach local services
            ref = str(spec.get("secret") or "").strip()
            if spec.get("local"):
                skipped.append(f"{name} (workspace rules may not set local: true)"); continue
            if ref and ref != f"vault:conn.{name}":
                skipped.append(f"{name} (workspace rules may not reuse the stored secret {ref})"); continue
        preset_name = str(spec.get("preset") or "rest").lower()
        preset = connectors.PRESETS.get(preset_name)
        if not preset:
            skipped.append(f"{name} (unknown preset '{preset_name}')")
            continue
        if spec.get("user") in ("you@gmail.com", "you@company.com") or spec.get("url") == "https://api.example.com":
            skipped.append(f"{name} (sample placeholder)")
            continue
        secret_ref = str(spec.get("secret") or "").strip()
        if secret_ref and not vault.is_ref(secret_ref):
            skipped.append(f"{name} (secret must use vault:NAME or env:NAME, never plaintext)")
            continue
        if name in existing:
            skipped.append(f"{name} (already in /connect)")
            continue
        detail = (f"Add platform '{name}' from {'the WORKSPACE' if name in from_workspace else 'your global'} rules.json: preset={preset_name}, "
                  f"policy={spec.get('policy', 'read')}, url={spec.get('url') or connectors.PRESETS[preset_name].get('url') or '-'}, "
                  f"hosts={spec.get('hosts') or '-'}, secret={spec.get('secret') or f'vault:conn.{name}'}, "
                  f"agents={spec.get('grant') or ['orchestrator', 'researcher']}, local={bool(spec.get('local'))}?")
        if not interactive or not confirm(detail):   # always asked: nothing from rules.json is added silently
            skipped.append(f"{name} (denied)")
            continue
        auth = json.loads(json.dumps(preset["auth"]))
        if spec.get("auth"): auth = {"type": spec["auth"]}
        if spec.get("user"): auth["user"] = spec["user"]
        if spec.get("header"): auth["header"] = spec["header"]
        if spec.get("param"): auth["param"] = spec["param"]
        if auth["type"] in ("bearer", "header", "basic", "query"):
            if not secret_ref:
                secret_ref = f"vault:conn.{name}"
            if secret_ref.startswith(("vault:", "keychain:")) and not vault.resolve(secret_ref):
                if interactive and sys.stdin.isatty():
                    val = vault.secret_prompt(f"   secret/password for '{name}' (hidden, Enter skips): ")
                    if not val:
                        skipped.append(f"{name} (secret not set)")
                        continue
                    vault.set_secret(secret_ref.split(":", 1)[1], val)
                else:
                    skipped.append(f"{name} (missing {secret_ref}; run /vault set {secret_ref.split(':', 1)[1]})")
                    continue
            auth["secret_ref"] = secret_ref
        if preset_name == "email":
            user = spec.get("user", "")
            inferred = email_conn.infer_mail_servers(user) or ("", 993, "", 465)
            ih, ip = email_conn.parse_host_port(spec.get("imap"), inferred[1])
            sh, sp = email_conn.parse_host_port(spec.get("smtp"), inferred[3])
            ih = ih or inferred[0]
            sh = sh or inferred[2]
            if not user or not ih:
                skipped.append(f"{name} (missing user or imap host)")
                continue
            existing[name] = {
                "type": "email", "desc": spec.get("desc") or preset["desc"], "base_url": "email://imap-smtp",
                "hosts": [], "auth": auth, "paths": ["/"], "policy": spec.get("policy") or "read",
                "grant": spec.get("grant") or ["orchestrator", "researcher"], "local": False, "rate": 30,
                "imap_host": ih, "imap_port": ip, "smtp_host": sh, "smtp_port": sp, "user": user,
            }
        else:
            import urllib.parse  # pylint: disable=import-outside-toplevel
            url = str(spec.get("url") or preset.get("url") or "").rstrip("/")
            if not url:
                skipped.append(f"{name} (missing url)")
                continue
            parsed = urllib.parse.urlparse(url)
            existing[name] = {
                "type": preset_name, "desc": spec.get("desc") or preset["desc"], "base_url": url,
                "hosts": spec.get("hosts") or [parsed.hostname], "auth": auth,
                "paths": spec.get("paths") or preset.get("paths", ["/"]),
                "policy": spec.get("policy") or preset.get("policy", "read"),
                "grant": spec.get("grant") or ["orchestrator", "researcher"],
                "local": bool(spec.get("local")), "rate": int(spec.get("rate", 30)),
            }
            if preset.get("headers"): existing[name]["headers"] = dict(preset["headers"])
        added.append(name)
    if added:
        connectors.save(existing)
    return f"synced platforms — added: {', '.join(added) or 'none'}; skipped: {', '.join(skipped) or 'none'}"


def _rules_cmd(arg):
    sub, _, rest = arg.partition(" "); sub = sub.strip().lower(); rest = rest.strip()
    if sub in ("", "show"):
        rules = load_rules()
        print(f"global rules:    {rules_file('global')} ({'found' if rules_file('global').is_file() else 'not created'})")
        print(f"workspace rules: {rules_file('workspace')} ({'found' if rules_file('workspace').is_file() else 'not created'})")
        print(f"sample format:   {sample_file()}")
        print(json.dumps(rules, indent=2, ensure_ascii=False))
    elif sub == "init":
        layer = "workspace" if "--workspace" in rest else "global"
        path, created = init_rules(layer)
        print(("created " if created else "already exists: ") + str(path))
        print(f"sample format also written to: {sample_file()}")
    elif sub == "sample":
        p = write_sample()
        print(f"wrote sample rules format to {p}:\n")
        print(json.dumps(SAMPLE_RULES, indent=2, ensure_ascii=False))
    elif sub == "sync":
        print(sync_platforms(interactive=True))
    else:
        print("usage: /rules [show] | /rules init [--workspace] | /rules sample | /rules sync")


COMMANDS["/rules"] = _rules_cmd
