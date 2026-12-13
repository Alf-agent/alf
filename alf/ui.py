"""Splash screen and prompt."""
import os
import shutil
import sys
from pathlib import Path
from .core import CFG, ROOT
from .memory import _mem_read, _skills

# ---------------------------------------------------------------- splash screen
_LOGO = (" █████╗ ██╗     ███████╗", "██╔══██╗██║     ██╔════╝", "███████║██║     █████╗  ",
         "██╔══██║██║     ██╔══╝  ", "██║  ██║███████╗██║     ", "╚═╝  ╚═╝╚══════╝╚═╝     ")

_ORANGE, _STOPS = (255, 140, 66), ((255, 140, 66), (224, 64, 251), (64, 196, 255))


def _cmode():
    if os.getenv("NO_COLOR") or not sys.stdout.isatty(): return "none"
    return "true" if os.getenv("COLORTERM", "").lower() in ("truecolor", "24bit") else "256"

def _fg(rgb, mode):
    r, g, b = rgb
    if mode == "true": return f"\033[38;2;{r};{g};{b}m"
    if mode == "256": return f"\033[38;5;{16 + 36 * round(r / 51) + 6 * round(g / 51) + round(b / 51)}m"
    return ""

def _lerp(t):
    seg = min(int(t * (len(_STOPS) - 1)), len(_STOPS) - 2); u = t * (len(_STOPS) - 1) - seg
    a, b = _STOPS[seg], _STOPS[seg + 1]
    return tuple(round(a[i] + (b[i] - a[i]) * u) for i in range(3))


def splash():
    mode, cols = _cmode(), shutil.get_terminal_size((100, 30)).columns
    on = mode != "none"; dim, bold, rst = ("\033[2m", "\033[1m", "\033[0m") if on else ("", "", "")
    def c(rgb): return _fg(rgb, mode)
    if os.getenv("ALF_SPLASH", "1") == "0":
        print(f"alf | model={CFG['model']} | {ROOT}"); return
    title = "✻ Welcome to Alf · local multi-agent assistant"
    print(c(_ORANGE) + "╭" + "─" * (len(title) + 2) + "╮\n│ " + bold + title + rst + c(_ORANGE) + " │\n╰" + "─" * (len(title) + 2) + "╯" + rst + "\n")
    if cols >= 40:
        w = max(len(ln) for ln in _LOGO)
        for ln in _LOGO:
            print("".join((c(_lerp(i / max(w - 1, 1))) + ch) if ch != " " else ch for i, ch in enumerate(ln.ljust(w))) + rst)
    ws = str(ROOT).replace(str(Path.home()), "~", 1)
    rows = [("model", CFG["model"]), ("endpoint", CFG["base_url"]), ("workspace", ws)]
    try:
        from .settings import summary
        rows.append(("settings", summary()))
    except Exception: pass
    if "_mem_read" in globals():
        try: rows.append(("memory", f"{len(_mem_read('semantic'))} facts · {len(_mem_read('episodic'))} episodes · {len(_skills())} skills"
                          + ("" if CFG.get("cognition", True) else "  (think/act/reflect OFF)")))
        except Exception: pass
    print()
    for k, v in rows: print(f"  {dim}{k:<10}{rst}{v}"[:cols + 12])
    tips = ["Describe the task in plain language; Alf routes it to the right agents.",
            "Be specific for the best results: name files, folders and formats.",
            "Talk to one agent directly with @coder, @writer, @designer ...",
            "/skill new teaches Alf a procedure, /memory shows what it remembers, /tools lists the tools.",
            "/help for more information."]
    print(f"\n{bold}Tips for getting started:{rst}")
    for i, t in enumerate(tips, 1): print(f"{i}. {t}"[:max(cols - 1, 30)])
    print(f"\n{dim} Type your request in natural language. Type 'exit' or Ctrl+C to quit.{rst}\n")


def _boxed_input():
    if os.getenv("ALF_BOX", "1") == "0": return input(f"agent[{ROOT.name}]> ")
    mode, cols = _cmode(), min(shutil.get_terminal_size((100, 30)).columns, 110)
    on = mode != "none"; col, dim, rst = (_fg(_ORANGE, mode), "\033[2m", "\033[0m") if on else ("", "", "")
    bar = "─" * max(cols - 2, 10)
    print(f"{dim}╭{bar}{rst}")
    try: return input((f"\001{col}\002│ ❯ \001{rst}\002") if on else "│ ❯ ")
    finally: print(f"{dim}╰{bar}{rst}")
