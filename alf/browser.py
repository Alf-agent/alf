"""Browser control by name: 'open chrome', 'open firefox and go to github.com', 'open chrome and start sending mail'.

Works in the CLI and the voice service. Simple, unambiguous commands run instantly (no model call); anything
more complex goes to the orchestrator, which has the same tools (open_browser, browser_compose_email, ...).
"""
import re
import shutil
import subprocess
import sys
import urllib.parse
import webbrowser
from . import core, settings
from .agents import ORCH
from .core import CFG, confirm, tool

COMMANDS = core.__dict__.setdefault("COMMANDS", {})
CFG.setdefault("browser", "")                       # default browser name ('' = the system default)
CFG.setdefault("mail_web", "")                      # gmail | outlook | office | yahoo | proton | icloud | mailto ('' = guess)
CFG.setdefault("browser_fast_path", True)           # run simple browser commands without a model call
settings.SCALARS.update({"browser": "str", "mail_web": "str", "browser_fast_path": "bool"})

# name -> macOS app, Linux binaries, Windows executable, AppleScript tab dialect (None = not scriptable)
BROWSERS = {
    "chrome":   {"label": "Google Chrome",  "mac": "Google Chrome",  "linux": ("google-chrome", "google-chrome-stable", "chrome"), "win": "chrome", "tabs": "chromium"},
    "firefox":  {"label": "Firefox",        "mac": "Firefox",        "linux": ("firefox", "firefox-esr"), "win": "firefox", "tabs": None},
    "safari":   {"label": "Safari",         "mac": "Safari",         "linux": (), "win": "", "tabs": "safari"},
    "edge":     {"label": "Microsoft Edge", "mac": "Microsoft Edge", "linux": ("microsoft-edge", "microsoft-edge-stable"), "win": "msedge", "tabs": "chromium"},
    "brave":    {"label": "Brave",          "mac": "Brave Browser",  "linux": ("brave-browser", "brave"), "win": "brave", "tabs": "chromium"},
    "chromium": {"label": "Chromium",       "mac": "Chromium",       "linux": ("chromium", "chromium-browser"), "win": "chromium", "tabs": "chromium"},
    "opera":    {"label": "Opera",          "mac": "Opera",          "linux": ("opera",), "win": "opera", "tabs": None},
    "vivaldi":  {"label": "Vivaldi",        "mac": "Vivaldi",        "linux": ("vivaldi", "vivaldi-stable"), "win": "vivaldi", "tabs": "chromium"},
    "arc":      {"label": "Arc",            "mac": "Arc",            "linux": (), "win": "", "tabs": None},
}
ALIASES = {
    "google chrome": "chrome", "chrome browser": "chrome", "کروم": "chrome", "گوگل کروم": "chrome",
    "mozilla": "firefox", "mozilla firefox": "firefox", "fire fox": "firefox", "فایرفاکس": "firefox",
    "microsoft edge": "edge", "ms edge": "edge", "brave browser": "brave", "سافاری": "safari",
    "kurum": "chrome", "koroom": "chrome", "krom": "chrome", "kroom": "chrome", "firefaks": "firefox", "safary": "safari",   # Persian names in English letters
    "browser": "default", "web browser": "default", "the browser": "default", "my browser": "default", "internet": "default", "مرورگر": "default",
}
SITES = {
    "gmail": "https://mail.google.com", "google": "https://www.google.com", "youtube": "https://www.youtube.com", "github": "https://github.com",
    "outlook": "https://outlook.live.com/mail/", "yahoo mail": "https://mail.yahoo.com", "proton mail": "https://mail.proton.me", "protonmail": "https://mail.proton.me",
    "google drive": "https://drive.google.com", "drive": "https://drive.google.com", "google docs": "https://docs.google.com", "calendar": "https://calendar.google.com",
    "maps": "https://maps.google.com", "chatgpt": "https://chatgpt.com", "claude": "https://claude.ai", "linkedin": "https://www.linkedin.com",
    "twitter": "https://x.com", "x": "https://x.com", "reddit": "https://www.reddit.com", "wikipedia": "https://www.wikipedia.org",
    "proton": "https://mail.proton.me", "proton email": "https://mail.proton.me", "proton e-mail": "https://mail.proton.me",
    "port on email": "https://mail.proton.me", "port on mail": "https://mail.proton.me",   # how speech recognition often hears "Proton Mail"
    "gmail email": "https://mail.google.com", "outlook email": "https://outlook.live.com/mail/",
    "stackoverflow": "https://stackoverflow.com", "stack overflow": "https://stackoverflow.com", "whatsapp": "https://web.whatsapp.com", "telegram": "https://web.telegram.org",
}
MAIL_WEB = {
    "gmail":   ("https://mail.google.com/mail/?view=cm&fs=1&", {"to": "to", "subject": "su", "body": "body"}),
    "outlook": ("https://outlook.live.com/mail/0/deeplink/compose?", {"to": "to", "subject": "subject", "body": "body"}),
    "office":  ("https://outlook.office.com/mail/deeplink/compose?", {"to": "to", "subject": "subject", "body": "body"}),
    "yahoo":   ("https://compose.mail.yahoo.com/?", {"to": "to", "subject": "subject", "body": "body"}),
    "proton":  ("https://mail.proton.me/u/0/inbox", None),      # no compose deep link: opens the mailbox
    "icloud":  ("https://www.icloud.com/mail/", None),
}
_DOMAIN_MAIL = {"gmail.com": "gmail", "googlemail.com": "gmail", "outlook.com": "outlook", "hotmail.com": "outlook", "live.com": "outlook",
                "msn.com": "outlook", "yahoo.com": "yahoo", "ymail.com": "yahoo", "proton.me": "proton", "protonmail.com": "proton", "pm.me": "proton",
                "icloud.com": "icloud", "me.com": "icloud", "mac.com": "icloud"}


def _platform():
    return "mac" if sys.platform == "darwin" else "win" if sys.platform.startswith("win") else "linux"


def resolve_browser(name):
    """'Google Chrome' / 'chrome' / 'firefox' / 'browser' -> a key of BROWSERS, 'default', or None."""
    n = " ".join(str(name or "").lower().replace("-", " ").split())
    if not n or n in ("default", "the default", "default browser", "open browser", "any", "system", "browser", "web browser", "my browser"):
        return (CFG.get("browser") or "default").lower()
    if n in BROWSERS: return n
    if n in ALIASES: return ALIASES[n]
    n2 = re.sub(r"\s*(browser|web browser)$", "", n).strip()
    if n2 in BROWSERS: return n2
    return ALIASES.get(n2)


def _mac_has(app):
    return subprocess.run(["open", "-Ra", app], capture_output=True, check=False).returncode == 0


def installed_browsers():
    out, plat = [], _platform()
    for key, b in BROWSERS.items():
        if plat == "mac" and _mac_has(b["mac"]): out.append(key)
        elif plat == "linux" and any(shutil.which(x) for x in b["linux"]): out.append(key)
        elif plat == "win" and b["win"] and shutil.which(b["win"]): out.append(key)
    return out


def normalize_url(target):
    """A site name, domain or URL -> an http(s)/mailto URL; text that is no URL becomes a web search. '' stays ''."""
    t = str(target or "").strip().strip("\"'")
    if not t: return ""
    low = re.sub(r"^(?:my|the|our)\s+", "", t.lower().rstrip("/. "))
    if low in SITES: return SITES[low]
    squashed = re.sub(r"[\s.-]+", "", low)        # speech often splits names: "Linked In", "You Tube", "Git Hub"
    for name, url in SITES.items():
        if " " not in name and squashed == name: return url
    if re.match(r"^(https?|mailto):", t, re.I): return t
    if re.match(r"^[a-z]+:", t, re.I): raise ValueError(f"only http(s) and mailto links can be opened (got '{t[:40]}')")
    if re.match(r"^[\w-]+(\.[\w-]+)+(:\d+)?(/\S*)?$", t): return "https://" + t
    return "https://www.google.com/search?q=" + urllib.parse.quote_plus(t)


def win_cmd_escape(url):
    """cmd.exe would treat & | < > ^ in a URL as command syntax ("...&calc" runs calc): escape them with ^, and never pass quotes."""
    u = str(url).replace('"', "%22").replace(" ", "%20")
    return re.sub(r'([&|<>^()%!])', r"^\1", u)


def _spawn(argv):
    subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)  # pylint: disable=consider-using-with


def launch(key, url=""):
    """Open the browser `key` (optionally at url). Returns a short status line; raises RuntimeError if it is not installed."""
    plat = _platform()
    if key == "default":
        webbrowser.open(url or "https://www.google.com", new=2)
        return "the default browser"
    b = BROWSERS[key]
    if plat == "mac":
        if not _mac_has(b["mac"]): raise RuntimeError(f"{b['label']} is not installed")
        _spawn(["open", "-a", b["mac"]] + ([url] if url else []))
    elif plat == "linux":
        exe = next((shutil.which(x) for x in b["linux"] if shutil.which(x)), None)
        if not exe: raise RuntimeError(f"{b['label']} is not installed")
        _spawn([exe] + ([url] if url else []))
    else:
        if not b["win"]: raise RuntimeError(f"{b['label']} is not available on Windows")
        _spawn(["cmd", "/c", "start", "", b["win"]] + ([win_cmd_escape(url)] if url else []))
    return b["label"]


def _not_installed(key, err):
    have = installed_browsers()
    return f"ERROR: {err}. Installed browsers: {', '.join(have) or 'none detected'} (or say 'open browser' for the default one)."


@tool("Open a web browser BY NAME (chrome, firefox, safari, edge, brave, chromium, opera, vivaldi, arc, or 'default'), optionally at a URL, "
      "site name (gmail, youtube, github...) or search text. Use it whenever the user says 'open chrome', 'open firefox and go to ...'.",
      browser=("string", "Browser name, e.g. chrome | firefox | safari | edge | brave | default", False),
      url=("string", "URL, domain, site name or search text (optional)", False))
def open_browser(browser="", url=""):
    key = resolve_browser(browser)
    if key is None: return _not_installed(browser, f"unknown browser '{browser}'")
    skipped = ""
    try: link = normalize_url(url)
    except ValueError as e:                  # e.g. chrome://settings or file: — never opened, but the browser itself still is
        link, skipped = "", f" (did not open '{url}': {e})"
    try: label = launch(key, link)
    except RuntimeError as e: return _not_installed(key, e)
    return f"opened {label}" + (f" at {link}" if link else "") + skipped


def mail_service(explicit=""):
    """Which web mail to use: explicit > the mail_web setting > the domain of a connected email account > gmail."""
    s = str(explicit or CFG.get("mail_web") or "").lower().strip()
    if s in MAIL_WEB or s == "mailto": return s
    try:
        from . import connectors  # pylint: disable=import-outside-toplevel
        for c in connectors.load().values():
            if c.get("type") == "email":
                dom = str(c.get("user", "")).rpartition("@")[2].lower()
                if dom in _DOMAIN_MAIL: return _DOMAIN_MAIL[dom]
    except Exception: pass
    return "gmail"


def compose_url(service, to="", subject="", body=""):
    if service == "mailto":
        q = urllib.parse.urlencode({k: v for k, v in (("subject", subject), ("body", body)) if v}, quote_via=urllib.parse.quote)
        return f"mailto:{urllib.parse.quote(to, safe='@,')}" + (f"?{q}" if q else "")
    base, keys = MAIL_WEB[service]
    if keys is None: return base
    vals = {keys["to"]: to, keys["subject"]: subject, keys["body"]: body}
    return base + urllib.parse.urlencode({k: v for k, v in vals.items() if v} or {keys["to"]: ""}, quote_via=urllib.parse.quote)


@tool("Start writing an email IN THE BROWSER: opens a new, pre-filled compose window (Gmail, Outlook, Yahoo...) in the named browser. "
      "The user reviews and presses Send themselves. Use it for 'open chrome and start sending mail'. To send directly through a connected account use email_send instead.",
      browser=("string", "Browser name (chrome, firefox, safari, ...) or empty for the default", False),
      to=("string", "Recipient address(es), comma separated. ONLY addresses the user gave; never invent one - leave empty if unknown", False),
      subject=("string", "Subject (optional)", False), body=("string", "Body text (optional)", False),
      service=("string", "gmail | outlook | office | yahoo | proton | icloud | mailto (empty = guess from settings / connected account)", False))
def browser_compose_email(browser="", to="", subject="", body="", service=""):
    # a small model fills in made-up addresses (recipient@example.com): never put those in a real email
    to = ",".join(x.strip() for x in str(to or "").split(",")
                  if x.strip() and not re.search(r"@(example|test|domain|email)\.(com|org|net)$|^(recipient|someone|user|name)@", x.strip(), re.I))
    svc = mail_service(service)
    url = compose_url(svc, to, subject, body)
    if svc == "mailto":
        webbrowser.open(url); return f"opened a new email in the default mail app{' to ' + to if to else ''}"
    res = open_browser(browser, url)
    if res.startswith("ERROR"): return res
    note = "" if MAIL_WEB[svc][1] else f" ({svc} has no compose link: press 'New message' there)"
    return f"{res.split(' at ')[0]} with a new {svc} email{' to ' + to if to else ''}{note}. Review it and press Send."


_TABS_SCRIPT = {
    "chromium": 'if application "{app}" is running then\n tell application "{app}"\n  set out to ""\n  repeat with w in windows\n   repeat with t in tabs of w\n'
                '    set out to out & (title of t) & " | " & (URL of t) & linefeed\n   end repeat\n  end repeat\n  return out\n end tell\nend if\nreturn "(not running)"',
    "safari": 'if application "{app}" is running then\n tell application "{app}"\n  set out to ""\n  repeat with w in windows\n   repeat with t in tabs of w\n'
              '    set out to out & (name of t) & " | " & (URL of t) & linefeed\n   end repeat\n  end repeat\n  return out\n end tell\nend if\nreturn "(not running)"',
}


@tool("List the open tabs (title | URL) of a browser. macOS only; works for Chrome, Edge, Brave, Chromium, Vivaldi and Safari.",
      browser=("string", "Browser name"))
def list_browser_tabs(browser):
    key = resolve_browser(browser)
    if key in (None, "default"): return "ERROR: name a browser, e.g. chrome or safari"
    b = BROWSERS[key]
    if _platform() != "mac" or not b["tabs"]: return f"ERROR: listing tabs is only supported on macOS for Chrome-family browsers and Safari, not {b['label']}"
    r = subprocess.run(["osascript", "-e", _TABS_SCRIPT[b["tabs"]].format(app=b["mac"])], capture_output=True, text=True, timeout=15, check=False)
    if r.returncode: return f"ERROR: {r.stderr.strip()[:200]} (allow the terminal to control {b['label']} in System Settings > Privacy & Security > Automation)"
    return r.stdout.strip()[:6000] or "no open tabs"


@tool("Close (quit) a browser by name. Asks the user first.", browser=("string", "Browser name"))
def close_browser(browser):
    key = resolve_browser(browser)
    if key in (None, "default"): return "ERROR: name the browser to close, e.g. chrome or firefox"
    b, plat = BROWSERS[key], _platform()
    if not confirm(f"Quit {b['label']}? Unsaved work in it may be lost."): return "denied by user"
    if plat == "mac": argv = ["osascript", "-e", f'tell application "{b["mac"]}" to quit']
    elif plat == "linux": argv = ["pkill", "-TERM", "-x", next((x for x in b["linux"] if shutil.which(x)), b["linux"][0] if b["linux"] else key)]
    else: argv = ["taskkill", "/IM", f"{b['win']}.exe"]
    r = subprocess.run(argv, capture_output=True, text=True, timeout=15, check=False)
    return f"closed {b['label']}" if r.returncode == 0 else f"ERROR: could not close {b['label']}: {(r.stderr or r.stdout).strip()[:200] or 'not running'}"


# ---------------------------------------------------------------- fast path: plain browser commands without a model call
_NAMES = sorted(set(BROWSERS) | set(ALIASES), key=len, reverse=True)
_B = "(?P<b>" + "|".join(re.escape(n) for n in _NAMES) + ")"
_LEAD = r"^(?:(?:hey|ok|okay|please|alf|alfi|can you|could you|would you|will you|i want you to|i want to|go ahead and|just)\s+)*"
_OPEN = r"(?:open|launch|start|run|fire up|bring up|show)"
_AND = r"(?:\s*,\s*|\s+)(?:and\s+|then\s+|and then\s+)?"
_MAIL = r"(?:start\s+|begin\s+)?(?:send(?:ing)?|writ(?:e|ing)|compos(?:e|ing)|draft(?:ing)?|new)\s+(?:a\s+|an\s+|new\s+|the\s+)?(?:e-?mail|mail|message|gmail)"
_EMAIL = r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"
_RX = [
    ("compose", re.compile(_LEAD + _OPEN + r"\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?" + _AND + _MAIL +
                           rf"(?:\s+to\s+(?P<to>{_EMAIL}(?:\s*(?:,|and)\s*{_EMAIL})*))?(?:\s+(?:about|subject|regarding|re)\s*:?\s+(?P<subj>.+?))?\s*$", re.I)),
    ("compose", re.compile(_LEAD + _MAIL + rf"(?:\s+to\s+(?P<to>{_EMAIL}))?\s+(?:in|on|with|using|from)\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?\s*$", re.I)),
    ("search",  re.compile(_LEAD + _OPEN + r"\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?" + _AND + r"(?:search|google|look up)\s+(?:for\s+)?(?P<q>.+?)\s*$", re.I)),
    ("open",    re.compile(_LEAD + _OPEN + r"\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?" + _AND + r"(?:go to|goto|open|visit|navigate to|load|show me|show)\s+(?P<u>\S+(?:\s\S+)?)\s*$", re.I)),
    ("open",    re.compile(_LEAD + r"(?:open|go to|visit|load|show)\s+(?P<u>(?:my\s+|the\s+)?\S+(?:\s\S+){0,2}?)\s+(?:in|on|with|using)\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?\s*$", re.I)),
    ("open",    re.compile(_LEAD + _OPEN + r"\s+(?:up\s+)?(?:the\s+|my\s+|a\s+)?" + _B + r"(?:\s+browser)?(?:\s+(?:please|now|for me))?\s*$", re.I)),
    ("open",    re.compile(r"^" + _B + r"\s+(?:را|رو)?\s*باز\s*کن\s*$")),
    # Persian "<browser> ro baz kon" that Whisper wrote in English letters ("Chrome Robosco", "Kurum, Ro, Baaz, Korn")
    ("open",    re.compile(r"^" + _B + r"[\s,]+(?:r[ou]+[\s,]*)?(?:b[aoe]+[sz]+[\s,]*k[ao]u?r?n?|b[ao]s+c?o|bosko|basko)\s*$", re.I)),
    ("close",   re.compile(_LEAD + r"(?:close|quit|exit|shut down|kill)\s+(?:the\s+|my\s+)?" + _B + r"(?:\s+browser)?(?:\s+(?:please|now))?\s*$", re.I)),
]


def parse_command(text):
    """A plain browser command -> (action, args) or None. Only whole, unambiguous commands match; anything else is for the model."""
    t = " ".join(str(text or "").split()).strip().rstrip(".!?؟").strip()
    if not t or len(t) > 200: return None
    for action, rx in _RX:
        m = rx.match(t)
        if not m: continue
        key = resolve_browser(m.group("b"))
        if key is None: continue
        g = m.groupdict()
        if action == "compose":
            to = re.sub(r"\s*(?:,|and)\s*", ",", g.get("to") or "")
            return "compose", {"browser": key, "to": to, "subject": (g.get("subj") or "").strip()}
        if action == "search": return "open", {"browser": key, "url": g["q"]}
        if action == "open": return "open", {"browser": key, "url": g.get("u") or ""}
        return action, {"browser": key}
    return None


def try_quick(text):
    """Run a plain browser command at once. Returns the reply for the user, or None when the request needs the model."""
    if not CFG.get("browser_fast_path", True): return None
    cmd = parse_command(text)
    if not cmd: return None
    action, args = cmd
    if action == "open" and args.get("url"):
        try: normalize_url(args["url"])
        except ValueError: return None          # e.g. file: or javascript: links: let the model explain
    fn = {"open": open_browser, "compose": browser_compose_email, "close": close_browser}[action]
    res = fn(**args)
    if res.startswith("ERROR"): return "⛔ " + res[len("ERROR: "):]
    if res == "denied by user": return "cancelled"
    return "✅ " + res[0].upper() + res[1:]


def _browser_cmd(arg):
    """/browser                list installed browsers and settings
       /browser <name> [url]   open a browser"""
    parts = (arg or "").split(None, 1)
    if not parts:
        print("installed browsers:", ", ".join(installed_browsers()) or "none detected")
        print(f"default: {CFG.get('browser') or 'system default'} | web mail: {mail_service()} | fast path: {'on' if CFG.get('browser_fast_path', True) else 'off'}")
        print("set with: /settings set browser chrome   /settings set mail_web gmail|outlook|office|yahoo|proton|icloud|mailto")
        print("just say: open chrome | open firefox and go to github.com | open chrome and start sending mail to bob@x.com about lunch")
        return
    print(open_browser(parts[0], parts[1] if len(parts) > 1 else ""))
COMMANDS["/browser"] = _browser_cmd


ORCH.tools = list(ORCH.tools) + [t for t in ("open_browser", "browser_compose_email", "list_browser_tabs", "close_browser") if t not in ORCH.tools]
ORCH.system += (" Browser control: you can open a browser BY NAME yourself with open_browser (chrome, firefox, safari, edge, brave, ... or 'default'), "
                "optionally at a URL, site name or search. For 'open <browser> and start sending/writing mail', call browser_compose_email (it opens a pre-filled "
                "compose window that the user sends); write the subject and body yourself when the user said what the mail is about. Use email_send only when "
                "the user wants the mail sent directly from a connected account. list_browser_tabs shows open tabs; close_browser quits a browser.")
