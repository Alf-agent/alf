"""Which language Alf talks in: English or Persian (Farsi), switched when the user asks.

  auto (default)  answer in the language of the user's message
  fa / en         the user asked ("speak Persian", "فارسی صحبت کن", "answer in English"): every later reply uses it
The spoken voice follows the reply text automatically (alf/tts.py picks a Persian or English voice).
"""
import re

from . import settings
from .agents import ORCH
from .core import CFG

CFG.setdefault("reply_lang", "auto")                 # auto | en | fa
CFG.setdefault("voice_languages", ["en", "fa"])      # what you speak to Alf; Whisper is limited to these
settings.SCALARS.update({"reply_lang": "str"})

NAMES = {"fa": "Persian (Farsi, written in Persian script)", "en": "English"}
_FA_WORDS = r"(persian|farsi|parsi|فارسی|پارسی)"
_EN_WORDS = r"(english|انگلیسی)"
_VERB_EN = r"(speak|talk|answer|reply|respond|chat|continue|switch(?: the language)? to|change(?: the language)? to|use)"
_VERB_FA = r"(صحبت|حرف|جواب|پاسخ|ادامه)"


def requested(text):
    """'fa' / 'en' when the message asks Alf to switch language, 'auto' for 'any language', else None."""
    t = (text or "").strip().lower()
    if not t: return None
    # a switch is a short instruction ("Alf, speak Persian", "from now on answer in English"), not a word inside a question
    # ("what is the answer to this English exercise?" must not change the language for the rest of the session)
    core_t = re.sub(r"^(?:(?:hey |ok |okay )?(?:alf|alfi|alfie)\b[\s,.!]*|please |from now on,? |now,? |and )+", "", t).strip()
    if re.search(r"\b(reply|answer|talk|speak)\b.*\b(in )?(my|the same|whatever) language\b|\bany language\b", t): return "auto"
    for code, words in (("fa", _FA_WORDS), ("en", _EN_WORDS)):
        if re.search(rf"^(?:please )?{_VERB_EN}\b[\w\s,]{{0,25}}?\b(in |to )?{words}", core_t) or (len(t.split()) <= 4 and re.search(rf"^(only |now )?in {words}\b", t)):
            return code
        if re.search(rf"(به\s*)?{words}\s*{_VERB_FA}", t) or re.search(rf"{_VERB_FA}\S*\s+(به\s*)?{words}", t):
            return code
    return None


ORCH.system += (" Your name is Alf (people also call you Alfi or Alfie; in Persian الف or آلفی): a message that is only your name or a "
                "greeting is the user calling you — answer in one short line (e.g. 'Yes? How can I help?'), never ask who Alf/Alfie is and never use tools for it."
                " Language: you speak English and Persian (Farsi). Answer in the language of the user's message unless a [Reply language] note "
                "says otherwise; write Persian in Persian script. If the user asks you to talk in Persian or English, just switch and confirm briefly in that language.")


def stt_languages():
    langs = [str(x).strip().lower() for x in (CFG.get("voice_languages") or []) if str(x).strip()]
    if CFG.get("reply_lang") in NAMES and CFG["reply_lang"] not in langs: langs.append(CFG["reply_lang"])
    return langs or ["en"]


_FA = r"[\u0600-\u06FF\uFB50-\uFDFF\uFE70-\uFEFF]"


def persian_ratio(text):
    """Share of Persian letters among Persian + Latin letters, ignoring code, URLs, paths and emails."""
    t = re.sub(r"```.*?```|`[^`]*`|https?://\S+|\S+@\S+|\S*/\S*", " ", str(text or ""), flags=re.S)
    fa, la = len(re.findall(_FA, t)), len(re.findall(r"[A-Za-z]", t))
    return fa / (fa + la) if fa + la else 0.0


def target(request):
    """The language the answer must be in: the one the user asked for, else the language of the request."""
    cur = CFG.get("reply_lang") or "auto"
    if cur in NAMES: return cur
    r = persian_ratio(request)
    if r >= 0.3: return "fa"
    return "en" if re.search(r"[A-Za-z]", request or "") else None


def system_note(request):
    """Language rule for the system prompt of this request (small models follow the system prompt best)."""
    t = target(request)
    return f" LANGUAGE FOR THIS REQUEST: write every reply to the user in {NAMES[t]}." if t else ""


def clean_answer(text):
    """Drop reasoning a small model leaked before its answer ('The user needs ... Answer: <answer>')."""
    s = str(text or "")
    m = re.search(r"(?im)^\s*(?:\*\*)?(?:final answer|answer|پاسخ(?: نهایی)?|جواب)(?:\*\*)?\s*[:：](?:\*\*)?\s*", s)
    reasoning = r"(?i)\b(the user|user (asks|wants|is asking|said)|i (need|should|will|must)|let me|okay,|we need|thinking|کاربر)\b"
    if m and m.start() > 0 and s[m.end():].strip() and re.search(reasoning, s[:m.start()]): return s[m.end():].strip()
    return s


def _translate(text, lang_code):
    from .codebase import ask_model  # pylint: disable=import-outside-toplevel
    sys_p = (f"Translate the user's text into {NAMES[lang_code]}. Keep the meaning, tone, markdown, numbers, names, code, commands, "
             "file paths, emails and URLs exactly as they are. Output only the translation.")
    return ask_model(sys_p, text + "\n/no_think")       # qwen3-style models: skip slow hidden reasoning for a plain translation


def finalize(reply, request):
    """Make sure the reply is in the language the user used (or asked for); translate it with the current model if not."""
    if not isinstance(reply, str) or not reply.strip() or reply.strip().lower() == "cancelled": return reply
    out = clean_answer(reply)
    want = target(request)
    r = persian_ratio(out)
    wrong = (want == "fa" and r < 0.3) or (want == "en" and r > 0.5)
    if wrong and re.search(r"[A-Za-z\u0600-\u06FF]{3}", out):
        try:
            tr = _translate(out, want)
            if tr and ((want == "fa") == (persian_ratio(tr) >= 0.3)): return tr
        except Exception:
            pass
    return out


def quick_fa(reply):
    """Persian wording for the instant browser replies, without a model call (None when there is no template)."""
    m = re.match(r"✅ Opened (.+?) with a new (\S+) email(?: to (\S+))?(.*?)\. Review it and press Send\.$", reply)
    if m:
        to = f" برای {m.group(3)}" if m.group(3) else ""
        return f"✅ {m.group(1)} را باز کردم و یک ایمیل جدید {m.group(2)}{to} آماده است. بررسی‌اش کن و دکمهٔ ارسال را بزن."
    m = re.match(r"✅ Opened (.+?)(?: at (\S+))?$", reply)
    if m: return f"✅ {m.group(1)} را باز کردم" + (f" ({m.group(2)})" if m.group(2) else "") + "."
    m = re.match(r"✅ Closed (.+)$", reply) or re.match(r"✅ Quit (.+)$", reply)
    if m: return f"✅ {m.group(1)} را بستم."
    m = re.match(r"✅ Volume set to (\d+)%$", reply)
    if m: return f"✅ صدا روی {m.group(1)} درصد تنظیم شد."
    fixed = {"✅ Muted the sound": "✅ صدا قطع شد.", "✅ Unmuted the sound": "✅ صدا وصل شد.", "✅ Locked the screen": "✅ صفحه قفل شد.",
             "✅ Display is sleeping": "✅ نمایشگر خاموش شد.", "✅ Dark mode on": "✅ حالت تاریک روشن شد.", "✅ Dark mode off": "✅ حالت روشن فعال شد.",
             "✅ Wi-Fi turned on": "✅ وای‌فای روشن شد.", "✅ Wi-Fi turned off": "✅ وای‌فای خاموش شد.", "cancelled": "لغو شد."}
    if reply in fixed: return fixed[reply]
    return None


def note(request):
    """Instruction appended to a request so the orchestrator answers in the right language ('' when nothing to add)."""
    want = requested(request)
    if want: CFG["reply_lang"] = want
    cur = CFG.get("reply_lang") or "auto"
    if cur in NAMES:
        return (f"\n\n[Reply language] Write your final answer to the user in {NAMES[cur]}, even if this message is in another "
                "language, until the user asks for a different language. Keep code, file names, commands and URLs unchanged.")
    if re.search(r"[\u0600-\u06FF]", request or ""):
        return "\n\n[Reply language] The user wrote in Persian: answer in Persian (Farsi, Persian script)."
    return ""
