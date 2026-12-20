"""Models as sub-agents: say "use gemini to ..." in a prompt. Models and tokens come from your /model settings (settings.json); per-agent model routing."""
import getpass
import os
import re
import threading
import time
from openai import OpenAI
from . import core, runner, settings
from .agents import AGENTS, ORCH, Agent
from .core import CFG, REG

HOME = settings.global_dir()
COMMANDS = core.__dict__.setdefault("COMMANDS", {})

PRESETS = {  # OpenAI-compatible endpoints, used only to set a provider up the first time
    "gemini": {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai/", "env": "GEMINI_API_KEY", "prefer": r"flash"},
    "openai": {"base_url": "https://api.openai.com/v1", "env": "OPENAI_API_KEY", "prefer": r"^gpt-"},
    "openrouter": {"base_url": "https://openrouter.ai/api/v1", "env": "OPENROUTER_API_KEY", "prefer": None},
}
ALIASES = {"google": "gemini", "جمینای": "gemini", "جیمینای": "gemini", "جمنای": "gemini", "chatgpt": "openai", "gpt": "openai"}
_EXCLUDE = r"embed|tts|image|imagen|veo|audio|live|aqa|vision|moderation|whisper|dall|transcribe|realtime|search|robotics|computer-use"
_WORKER_EXCLUDE = {"delegate", "ask_user", "finish", "install_package"}


# ---------------------------------------------------------------- the models you configured with /model
def configured():
    return settings.merged()["models"]          # name -> {base_url, token, ...}

def _norm(url): return str(url or "").rstrip("/")

def _version(name):
    m = re.findall(r"\d+(?:\.\d+)?", name)
    return float(m[0]) if m else 0.0

_cache = {"t": 0.0, "ids": []}
def local_ids():
    if time.time() - _cache["t"] < 30: return _cache["ids"]
    try: ids = [m.id for m in core.client.with_options(timeout=3, max_retries=0).models.list().data]
    except Exception: ids = []
    _cache.update(t=time.time(), ids=ids); return ids


# ---------------------------------------------------------------- providers and routing
class Provider:  # pylint: disable=too-few-public-methods
    """Configuration holder for one model provider."""
    def __init__(self, name, base_url, model, key):
        self.name, self.model, self.base_url = name, model, base_url
        self.client = OpenAI(base_url=base_url, api_key=key or "none", timeout=300, max_retries=1)

_tls = threading.local()
PRE_CALL = []   # hooks(agent, kwargs) run before every LLM call of the agent loops

def current_agent():
    s = getattr(_tls, "stack", None)
    return s[-1] if s else None

class _Completions:  # pylint: disable=too-few-public-methods
    def __init__(self, base): self._base = base
    def create(self, **kw):
        agent = current_agent()
        for hook in PRE_CALL: hook(agent, kw)
        prov = getattr(agent, "llm", None)
        if prov is None: return self._base.chat.completions.create(**kw)
        kw["model"] = prov.model
        try: return prov.client.chat.completions.create(**kw)
        except Exception as e:
            raise RuntimeError(f"{prov.name} ({prov.model}) request failed: {type(e).__name__}: {str(e)[:300]}. If the token is wrong run: /model token {prov.model}") from None

class _Chat:  # pylint: disable=too-few-public-methods
    def __init__(self, base): self.completions = _Completions(base)

class ClientProxy:  # pylint: disable=too-few-public-methods
    def __init__(self, base): self._base, self.chat = base, _Chat(base)
    def __getattr__(self, k): return getattr(self._base, k)

if not isinstance(runner.client, ClientProxy):
    runner.client = ClientProxy(runner.client)
    _orig_loop = runner.loop
    def _loop(agent, messages, indent=""):
        stack = _tls.__dict__.setdefault("stack", [])
        stack.append(agent)
        try: return _orig_loop(agent, messages, indent)
        finally: stack.pop()
    runner.loop = _loop


# ---------------------------------------------------------------- sub-agents backed by a model
EXTRA = {}   # agent name -> label shown to the orchestrator

def announce(name, label):
    EXTRA[name] = label
    REG["delegate"]["params"]["agent"] = ("string", "coder tester reviewer researcher writer designer downloader architect" + "".join(f" {n}" for n in EXTRA))
    mark = f"[sub-agent {name}]"
    if mark not in ORCH.system:
        ORCH.system += (f" {mark} {label}: delegate to it with agent='{name}' when the user asks to use it. You stay in control of the process: give it full context and "
                        "exact paths, verify its result yourself, and talk to the user yourself (the sub-agent never does).")

def register_model_agent(name, provider):
    tools = []
    for a in ("coder", "researcher", "writer"):
        for t in AGENTS[a].tools:
            if t in REG and t not in _WORKER_EXCLUDE and t not in tools: tools.append(t)
    agent = Agent(name, f"You are '{name}', a capable engineer and researcher backed by the model {provider.model}. Do the task you are given completely with your tools: "
                        "write complete working files (never placeholders), verify them, then reply with a short summary and the file paths. You cannot talk to the user; "
                        "if you are blocked, say exactly what is missing and the orchestrator will ask.", tools)
    agent.llm = provider
    AGENTS[name] = agent
    announce(name, f"model {provider.model}")
    return agent


# ---------------------------------------------------------------- detecting a model in the prompt
_VERB = r"(?:@|\b(?:use|using|with|via|through|ask|let)\s+(?:the\s+)?|(?:با|از|توسط)\s+)"

def _known():
    known = {p: p for p in PRESETS}
    known.update(ALIASES)
    for n in configured():
        known[n.lower()] = n
        family = re.split(r"[-:/_ ]", n.lower())[0]
        if len(family) >= 4: known.setdefault(family, n)
    return known

_PRODUCT = r"(?:fonts?|drive|docs?|sheets?|slides|cloud|maps?|analytics|calendar|chrome|workspace|accounts?|search|translate|forms?|meet|colab|firebase|play|pay|ads|tag manager)"   # "using Google Fonts" is not a model

def mention_info(line):
    """(provider or model name, the text that matched, matched through an alias like 'google'?) or None. The model that runs the orchestrator itself is ignored."""
    low = line.lower()
    def hit(tok): return re.search(rf"{_VERB}{re.escape(tok)}(?![\w.-])(?!\s+{_PRODUCT}\b)", low) or re.search(rf"(?:^|[\n.;]\s*){re.escape(tok)}\s*[,:]", low)
    known = _known()
    for tok in sorted(known, key=len, reverse=True):
        if known[tok] != CFG["model"]:
            m = hit(tok)
            if m: return known[tok], m.group(0).strip(" \n.;"), tok in ALIASES
    for mid in local_ids():
        if mid == CFG["model"]: continue
        for tok in (mid.lower(), mid.lower().split(":")[0]):
            if len(tok) >= 4:
                m = hit(tok)
                if m: return mid, m.group(0).strip(" \n.;"), False
    return None

def mention(line):
    info = mention_info(line)
    return info[0] if info else None


# ---------------------------------------------------------------- setting a provider up (the first time)
def _yn(msg): return input(f"   {msg} [Y/n] ").strip().lower() in ("", "y", "yes")

def _secret(prompt):
    try: return getpass.getpass(prompt).strip()
    except Exception: return input(prompt).strip()

def list_models(base_url, key):
    data = OpenAI(base_url=base_url, api_key=key, timeout=20, max_retries=0).models.list().data
    return sorted({m.id.split("/", 1)[1] if m.id.startswith("models/") else m.id for m in data})

def choose_model(ids, prefer):
    cand = [i for i in ids if re.search(prefer or ".", i) and not re.search(_EXCLUDE, i)] or ids
    cand = sorted(cand, key=lambda i: (-_version(i), len(i), i))[:8]
    print("   available models: " + ", ".join(cand))
    ans = input(f"   model to use (Enter = {cand[0]}): ").strip()
    return cand[int(ans) - 1] if ans.isdigit() and 0 < int(ans) <= len(cand) else (ans or cand[0])

def setup_provider(provider):
    p = PRESETS[provider]
    print(f"\n⚠ the model provider '{provider}' is not configured yet, so I need an API key or token for it.")
    env = p["env"] if os.getenv(p["env"]) and _yn(f"found {p['env']} in your environment. use it?") else ""
    for attempt in range(3):
        key = os.getenv(env, "") if env else _secret(f"   paste your {provider} API key / token (hidden; saved in {settings.layer_file('global')}, mode 600; empty = cancel): ")
        if not key: print("   cancelled"); return False
        try: ids = list_models(p["base_url"], key); break
        except Exception as e:
            print(f"   ✗ could not use that key: {type(e).__name__}: {str(e)[:160]}")
            if env: env = ""
            if attempt == 2: return False
    model = choose_model(ids, p["prefer"])
    settings.save_model(model, p["base_url"], f"env:{env}" if env else key, "global")
    return True


# ---------------------------------------------------------------- turning a name into a usable sub-agent
def _register_entry(model, entry, agent_name):
    base = entry.get("base_url") or settings.BASE_SETTINGS.get("base_url") or CFG["base_url"]
    key = settings.resolve_secret(entry.get("token", ""))
    if key in ("", "none") and not settings.is_local(base):
        print(f"⚠ no token for '{model}'. Set it with: /model token {model}"); return None
    a = AGENTS.get(agent_name)
    if a is None or getattr(a, "llm", None) is None or a.llm.model != model:
        register_model_agent(agent_name, Provider(agent_name, base, model, key if key != "none" else ""))
    return agent_name

def ensure(name):
    """Make sure `name` (a provider like gemini, or a model name) is usable as a sub-agent. Returns the agent name, or None if the user cancelled."""
    models = configured()
    if name in PRESETS:
        def mine():
            base = _norm(PRESETS[name]["base_url"])
            return [n for n, e in configured().items() if _norm(e.get("base_url")) == base or n.lower().startswith(name)]
        cands = mine()
        if not cands:
            if not setup_provider(name): return None
            cands = mine()
        best = sorted(cands, key=lambda n: (0 if re.search(PRESETS[name]["prefer"] or ".", n) else 1, -_version(n), len(n)))[0]
        return _register_entry(best, configured()[best], name)
    if name in models: return _register_entry(name, models[name], re.sub(r"\W+", "_", name).strip("_"))
    if name in local_ids():                       # a model that the current server already serves
        return _register_entry(name, {"base_url": settings.BASE_SETTINGS.get("base_url") or CFG["base_url"], "token": CFG.get("api_key") or "none"}, re.sub(r"\W+", "_", name).strip("_"))
    print(f"⚠ model '{name}' is not defined. Add it with: /model add {name} --url <base_url> --token <token|env:VAR>")
    return None

def prepare(line):
    """Called for every prompt. Returns '' (no model mentioned), a routing note for the orchestrator, or None (cancelled)."""
    info = mention_info(line)
    if not info: return ""
    name, phrase, via_alias = info
    if via_alias and input(f"   you wrote '{phrase}'. Use the model '{name}' as a sub-agent for this task? (no = stay with the current model) [y/N] ").strip().lower() not in ("y", "yes"): return ""
    agent = ensure(name)
    if not agent:
        return None if _yn("continue with the default local model instead?") is False else ""
    return (
        f"\n\n[routing] The user asked for the sub-agent '{agent}' (model {AGENTS[agent].llm.model}). "
        f"Delegate the implementation to agent=\"{agent}\" with full context, exact file paths and expected_files, "
        "then verify its result yourself and report to the user. You control the process and you talk to the user."
    )
