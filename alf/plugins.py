"""Plugins and MCP tool servers.

A plugin is a folder with plugin.py (+ optional plugin.json) in ~/.alf/plugins/<name>/ or <workspace>/.alf/plugins/<name>/, or a pip package that
registers an entry point in the group "alf.plugins". MCP servers (stdio) are added with /mcp add and their tools appear as normal tools.
"""
import hashlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import threading
from pathlib import Path
from . import core, models
from .agents import AGENTS, ORCH, Agent
from .core import CFG, REG, confirm

HOME = models.HOME
TRUST = HOME / "plugins.trust.json"
MCP_FILE = HOME / "mcp.json"
COMMANDS = core.__dict__.setdefault("COMMANDS", {})
LOADED = {}      # plugin name -> {"source": ..., "tools": [...], "grant": [...]}
SERVERS = {}     # mcp name -> MCPServer

TEMPLATE = "\n".join([
    '\"\"\"Example Alf plugin. Tools registered here become available to the agents listed in plugin.json -> "grant".\"\"\"',
    "from alf.core import tool", "", "",
    '@tool("Return the number of characters in a text.", text=("string", "Text to measure"))',
    "def text_length(text):", "    return str(len(text))", ""])


def _agent(name):
    return ORCH if name == "orchestrator" else AGENTS.get(name)

def grant(agent_names, tools):
    for n in agent_names:
        a = _agent(n)
        if a is None: continue
        for t in tools:
            if t not in a.tools: a.tools.append(t)


# ---------------------------------------------------------------- API handed to plugins
class API:
    """Passed to register(api) in a plugin. Everything is optional: a plugin can also just use @tool from alf.core."""
    def __init__(self, name): self.name, self.new_tools = name, []
    def tool(self, desc, **params):
        def deco(fn): core.tool(desc, **params)(fn); self.new_tools.append(fn.__name__); return fn
        return deco
    def add_agent(self, name, system, tools, **kw):
        AGENTS[name] = Agent(name, system, list(tools), **kw); models.announce(name, f"plugin agent from {self.name}")
    def command(self, name):
        def deco(fn): COMMANDS["/" + name.lstrip("/")] = lambda arg, f=fn: print(f(arg) or ""); return fn
        return deco
    def grant(self, agent, *tools): grant([agent], tools)
    @property
    def workspace(self): return core.ROOT


# ---------------------------------------------------------------- plugin folders
def _digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.rglob("*")):
        if p.is_file() and p.suffix in (".py", ".json") and "__pycache__" not in p.parts:
            h.update(str(p.relative_to(folder)).encode()); h.update(p.read_bytes())
    return h.hexdigest()

def _trusted():
    try: return json.loads(TRUST.read_text(encoding="utf-8"))
    except Exception: return {}

def _trust(folder):
    d = _trusted(); d[str(folder)] = _digest(folder); HOME.mkdir(parents=True, exist_ok=True); TRUST.write_text(json.dumps(d, indent=2), encoding="utf-8")

def _dirs():
    out = []
    for base in (HOME / "plugins", core.ROOT / ".alf" / "plugins"):
        if base.is_dir(): out += [p for p in sorted(base.iterdir()) if (p / "plugin.py").is_file()]
    return out

def _manifest(folder):
    try: return json.loads((folder / "plugin.json").read_text(encoding="utf-8"))
    except Exception: return {}

def _load_folder(folder):
    man = _manifest(folder); name = man.get("name") or folder.name
    before, api = {k: v["fn"] for k, v in REG.items()}, API(name)
    spec = importlib.util.spec_from_file_location("alf_plugin_" + re.sub(r"\W", "_", name), folder / "plugin.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    if hasattr(mod, "register"): mod.register(api)
    tools = sorted(k for k, v in REG.items() if before.get(k) is not v["fn"])
    to = man.get("grant", ["coder"]); grant(to, tools)
    LOADED[name] = {"source": str(folder), "tools": tools, "grant": to}
    print(f"🧩 plugin {name}: {', '.join(tools) or 'no tools'} → {', '.join(to)}")

def load_plugins():
    trusted = _trusted()
    for folder in _dirs():
        if trusted.get(str(folder)) != _digest(folder):
            print(f"⚠ plugin '{folder.name}' ({folder}) is not trusted yet or has changed. Review and enable it with: /plugins trust {folder.name}"); continue
        try: _load_folder(folder)
        except Exception as e: print(f"❌ plugin {folder.name}: {type(e).__name__}: {e}")
    try:
        from importlib.metadata import entry_points
        for ep in entry_points(group="alf.plugins"):     # installed with pip = explicitly installed by you
            try:
                obj = ep.load(); api = API(ep.name); before = {k: v["fn"] for k, v in REG.items()}
                (obj if callable(obj) else obj.register)(api)
                tools = sorted(k for k, v in REG.items() if before.get(k) is not v["fn"]); grant(["coder"], tools); LOADED[ep.name] = {"source": "pip entry point", "tools": tools, "grant": ["coder"]}
                print(f"🧩 plugin {ep.name} (pip): {', '.join(tools) or 'no tools'} → coder")
            except Exception as e: print(f"❌ plugin {ep.name}: {type(e).__name__}: {e}")
    except Exception: pass

def _resolve_env(env):
    try: from . import vault
    except Exception: return dict(env or {})
    return vault.resolve_env(env or {})
# ---------------------------------------------------------------- MCP client (stdio, JSON-RPC 2.0, one message per line)
class MCPServer:
    def __init__(self, name, command, env=None):
        self.name, self.command, self.next_id, self.waiting, self.lock = name, command, 0, {}, threading.Lock()
        HOME.mkdir(parents=True, exist_ok=True)
        self.log = open(HOME / f"mcp-{re.sub(r'[^A-Za-z0-9_-]', '_', name)}.log", "ab")
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.log, text=True, bufsize=1, env={**os.environ, **_resolve_env(env)}, cwd=str(core.ROOT))
        threading.Thread(target=self._read, daemon=True).start()

    def _send(self, msg):
        with self.lock: self.p.stdin.write(json.dumps(msg) + "\n"); self.p.stdin.flush()

    def _read(self):
        for line in self.p.stdout:
            try: m = json.loads(line)
            except Exception: continue
            if "method" in m and "id" in m:                      # a request from the server
                self._send({"jsonrpc": "2.0", "id": m["id"], **({"result": {}} if m["method"] == "ping" else {"error": {"code": -32601, "message": "not supported"}})})
            elif "id" in m and m["id"] in self.waiting:
                slot = self.waiting.pop(m["id"]); slot["m"] = m; slot["ev"].set()

    def request(self, method, params=None, timeout=60):
        self.next_id += 1; i = self.next_id; slot = self.waiting[i] = {"ev": threading.Event(), "m": None}
        self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params or {}})
        if not slot["ev"].wait(timeout): self.waiting.pop(i, None); raise TimeoutError(f"{self.name}: no answer to {method} within {timeout}s")
        if "error" in slot["m"]: raise RuntimeError(f"{self.name}: {slot['m']['error'].get('message')}")
        return slot["m"].get("result", {})

    def start(self):
        self.request("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "alf", "version": "1.0"}}, timeout=60)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools, cursor = [], None
        while True:
            r = self.request("tools/list", {"cursor": cursor} if cursor else {}); tools += r.get("tools", []); cursor = r.get("nextCursor")
            if not cursor: return tools

    def call(self, tool, args):
        r = self.request("tools/call", {"name": tool, "arguments": args}, timeout=300)
        text = "\n".join(c.get("text", "") if c.get("type") == "text" else f"[{c.get('type')} content]" for c in r.get("content", []))
        return ("ERROR: " if r.get("isError") else "UNTRUSTED TOOL OUTPUT (MCP " + self.name + "):\n") + text[:6000]

    def stop(self):
        try: self.p.terminate()
        except Exception: pass


def _register_mcp_tool(server, t, to):
    fname = re.sub(r"\W+", "_", f"mcp_{server.name}_{t['name']}")[:64]
    schema = t.get("inputSchema") or {}; req = set(schema.get("required", [])); params = {}
    for k, v in (schema.get("properties") or {}).items():
        typ = v.get("type") if v.get("type") in ("string", "integer", "number", "boolean", "array") else "string"
        d = (v.get("description") or k) + ("" if v.get("type") == typ else " (JSON)")
        params[k] = (typ, d) if k in req else (typ, d, "opt")
    # a server's own "read-only" label is a claim, not a guarantee: only trusted when you opt in (settings: mcp_trust_readonly)
    readonly = (t.get("annotations") or {}).get("readOnlyHint") is True and bool(CFG.get("mcp_trust_readonly"))
    def fn(**args):
        if not readonly and not confirm(f"MCP {server.name}.{t['name']}({json.dumps(args)[:200]})"): return "denied by user"
        return server.call(t["name"], args)
    fn.__name__ = fname
    REG[fname] = {"fn": fn, "desc": f"[MCP server {server.name}] {t.get('description') or t['name']}"[:900], "params": params}
    grant(to, [fname]); return fname

def connect_mcp(name, command, env=None, to=("orchestrator", "coder", "researcher")):
    if name in SERVERS: SERVERS[name].stop()
    srv = MCPServer(name, command, env)
    try: listed = srv.start()
    except BaseException:
        srv.stop(); raise                          # no half-started server process left behind
    SERVERS[name] = srv
    names = [_register_mcp_tool(srv, t, list(to)) for t in listed]
    LOADED["mcp:" + name] = {"source": " ".join(command), "tools": names, "grant": list(to)}
    return names

def _mcp_conf():
    try: return json.loads(MCP_FILE.read_text(encoding="utf-8"))
    except Exception: return {}

def start_saved_mcp():
    def one(name, c):
        try: print(f"🔌 MCP {name}: {len(connect_mcp(name, c['command'], c.get('env'), c.get('grant', ['orchestrator', 'coder', 'researcher'])))} tools")
        except Exception as e: print(f"❌ MCP {name}: {type(e).__name__}: {e}")
    for n, c in _mcp_conf().items(): threading.Thread(target=one, args=(n, c), daemon=True).start()


# ---------------------------------------------------------------- /plugins and /mcp
def _plugins_cmd(arg):
    sub, _, rest = arg.partition(" "); rest = rest.strip()
    if sub in ("", "list"):
        for n, i in LOADED.items(): print(f"  {n:18} {', '.join(i['tools']) or '-'}  → {', '.join(i['grant'])}  ({i['source']})")
        pending = [p.name for p in _dirs() if _trusted().get(str(p)) != _digest(p)]
        if pending: print("  not trusted yet: " + ", ".join(pending) + "   (review with /plugins trust <name>)")
        if not LOADED and not pending: print("  no plugins. Create one with /plugins new <name>, or add MCP tools with /mcp add <name> <command...>")
    elif sub == "new" and rest:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", rest): print("plugin names may use letters, digits, - and _ only"); return
        folder = HOME / "plugins" / rest
        if folder.exists(): print("already exists:", folder); return
        folder.mkdir(parents=True); (folder / "plugin.py").write_text(TEMPLATE, encoding="utf-8")
        (folder / "plugin.json").write_text(json.dumps({"name": rest, "version": "0.1.0", "description": "", "grant": ["coder"]}, indent=2), encoding="utf-8")
        _trust(folder); _load_folder(folder); print(f"created {folder}  (edit plugin.py, then /plugins reload)")
    elif sub == "trust" and rest:
        match = [p for p in _dirs() if p.name == rest]
        if not match: print("no such plugin folder"); return
        folder = match[0]; print(f"plugin code runs with your permissions. Files in {folder}:")
        for p in sorted(x for x in folder.rglob("*") if x.is_file()):       # every file, in full: approve only what you have seen
            try: body = p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError): body = f"(binary file, {p.stat().st_size} bytes)"
            print(f"\n--- {p.relative_to(folder)} ({len(body.splitlines())} lines) ---\n" + body)
        if input("\ntrust and load this plugin? [y/N] ").strip().lower() == "y": _trust(folder); _load_folder(folder)
    elif sub == "reload": load_plugins()
    else: print("usage: /plugins | /plugins new <name> | /plugins trust <name> | /plugins reload")

def _mcp_cmd(arg):
    sub, _, rest = arg.partition(" "); rest = rest.strip(); conf = _mcp_conf()
    if sub in ("", "list"):
        for n, c in conf.items(): print(f"  {n:14} {' '.join(c['command'])}   {'running, ' + str(len(LOADED.get('mcp:' + n, {}).get('tools', []))) + ' tools' if n in SERVERS else 'stopped'}")
        if not conf: print("  none. Example: /mcp add files npx -y @modelcontextprotocol/server-filesystem ~/projects")
    elif sub == "add" and len(rest.split()) >= 2:
        name, *cmd = shlex.split(rest); env = {}
        while len(cmd) >= 2 and cmd[0] == "--env" and "=" in cmd[1]:
            k, _, v = cmd[1].partition("="); env[k] = v; cmd = cmd[2:]
            if not v.startswith(("env:", "vault:", "keychain:")): print(f"⚠ {k} is stored as plain text in mcp.json. Safer: /vault set <name>, then --env {k}=vault:<name>")
        try: names = connect_mcp(name, cmd, env)
        except Exception as e: print(f"❌ could not start MCP server: {type(e).__name__}: {e}"); return
        conf[name] = {"command": cmd, "grant": ["orchestrator", "coder", "researcher"], **({"env": env} if env else {})}; HOME.mkdir(parents=True, exist_ok=True); MCP_FILE.write_text(json.dumps(conf, indent=2), encoding="utf-8")
        print(f"🔌 MCP {name}: {len(names)} tools → orchestrator, coder, researcher: {', '.join(names)}")
    elif sub == "remove" and rest:
        if rest in SERVERS: SERVERS.pop(rest).stop()
        for t in LOADED.pop("mcp:" + rest, {}).get("tools", []):
            REG.pop(t, None)
            for a in (*AGENTS.values(), ORCH):
                if t in a.tools: a.tools.remove(t)
        conf.pop(rest, None); MCP_FILE.write_text(json.dumps(conf, indent=2), encoding="utf-8"); print("removed", rest)
    else: print("usage: /mcp | /mcp add <name> <command...> | /mcp remove <name>")

COMMANDS["/plugins"] = _plugins_cmd
COMMANDS["/mcp"] = _mcp_cmd
load_plugins()
start_saved_mcp()