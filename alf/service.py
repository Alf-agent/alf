"""Always-on wake-word ('alf' / 'alfi') voice & camera service with mic-collision avoidance."""
import itertools
import queue
import re
import os
import tempfile
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import camera, core, media, reasoning, rules, settings, tasks  # pylint: disable=unused-import
from .cognition import ui_ack, ui_answer, ui_warn
from .core import CFG, confirm
from .preflight import preflight

COMMANDS = core.__dict__.setdefault("COMMANDS", {})

_SERVICE = {"thread": None, "stop": threading.Event(), "state": "stopped", "cam": False, "last_wake": ""}

_WAKE_SYNONYMS = {
    "alf": ("alf", "alph", "alef", "elf", "alfe", "الف", "آلف", "علف"),
    "alfi": ("alfi", "alfie", "alphy", "alfy", "alfey", "alfee", "alfی", "alfي", "الفی", "آلفی", "علفی"),
}

_CAMERA_INTENT_RE = re.compile(
    r"\b(?:open|start|turn\s+on|enable|use|check|read|show)\s+(?:the\s+|my\s+)?(?:camera|webcam)\b"
    r"|\b(?:look\s+at|see\s+me|what\s+am\s+i\s+holding|in\s+front\s+of\s+(?:the\s+)?camera|take\s+a\s+photo)\b",
    re.I,
)
_BARE_CAMERA_OPEN_RE = re.compile(
    r"^(?:please\s+)?(?:open|start|turn\s+on|enable)\s+(?:the\s+|my\s+)?(?:camera|webcam)(?:\s+(?:please|now))?[.!?]*$",
    re.I,
)


_COMMON_WORDS = {"elf", "الف", "علف"}     # real words too: at the END of a sentence they count as a call only after a comma


def _wake_variants(wake_words):
    out = []
    for w in wake_words or ("alf", "alfi"):
        low = str(w or "").strip().lower()
        if not low: continue
        out.append(low)
        out.extend(_WAKE_SYNONYMS.get(low, ()))
    return tuple(dict.fromkeys(out))


def extract_wake_command(text, wake_words=None):
    """Return (matched: bool, command_after_wake_word: str).
    Only matches when the user calls Alf by a configured wake word ('alf' / 'alfi').
    """
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    words = _wake_variants(wake_words or rules.load_rules().get("wake_words"))
    if not words:
        return False, ""
    alt = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
    lead = rf"^(?:(?:hey|ok|okay|hi|hello|yo|please)\s+)*({alt})(?:\b|[,.:;!?،؛؟])"
    m = re.match(lead, raw, re.I)
    if m:
        rest = re.sub(r"^[,.:;!?،؛؟\s-]+", "", raw[m.end():]).strip()
        return True, rest
    # Also allow wake word at the end of a short address, e.g. "check my email, alfi"
    tail = rf"(,\s*|\s+)({alt})[.!?]*$"
    m2 = re.search(tail, raw, re.I)
    if m2 and m2.group(2).lower() in _COMMON_WORDS and "," not in m2.group(1) and "،" not in m2.group(1):
        m2 = None                                          # "show me the best elf" is not a call; "check my email, elf" is
    if m2:
        before = raw[:m2.start()].strip(" ,.;:!?")
        return True, before
    return False, ""


_GREETING_ONLY = re.compile(
    r"^(?:hey|hi|hello|yo|ok|okay|yes|yeah|you there|are you there|are you listening|wake up|سلام|هی|الو|بیداری|هستی|اونجایی"
    r"|(?:are|can|do) you (?:hear|hearing|listen|listening)(?: to)? me|are you (?:with me|awake|on|online|ready)|you hear me"
    r"|(?:صدا(?:ی)?\s?م(?:و|را)?\s?)?می\s?‌?شنوی|صدامو داری|گوش می\s?‌?دی)"
    r"(?:\s+(?:there|buddy|again|now|جان))?[\s,.!?؟،]*$", re.I)


def is_just_a_call(cmd, wake_words=None):
    """True when what's left after the wake word is nothing, another wake word, or a bare greeting ('hey', 'are you there?')."""
    t = re.sub(r"[\s,.!?؟،؛:;-]+", " ", str(cmd or "")).strip()
    if not t: return True
    for _ in range(3):                                   # "Alf, Alfie" / "hey Alfi Alf"
        matched, rest = extract_wake_command(t, wake_words)
        if not matched: break
        t = rest.strip(" ,.!?؟،")
        if not t: return True
    return bool(_GREETING_ONLY.match(t))


def wants_camera(text):
    return bool(_CAMERA_INTENT_RE.search(str(text or "")))


def is_bare_camera_open(text):
    return bool(_BARE_CAMERA_OPEN_RE.match(str(text or "").strip()))


def _build_service_prompt(prompt, cam_obs="", voice_tone=""):
    parts = []
    if cam_obs:
        parts.append(f"[Live camera observation & user emotion]\n{cam_obs}")
    if voice_tone:
        parts.append(f"[Voice tone & emotion cues]\n{voice_tone}")
    parts.append(
        "[Instruction]\nUnderstand both the user's request and their apparent emotion/tone from the camera and/or voice cues, "
        "and answer directly, empathetically, and concisely, in the same language as the user prompt (Persian prompt -> Persian answer)."
    )
    parts.append(f"User prompt: {prompt}")
    return "\n\n".join(parts)


def _languages(svc_cfg):
    """Languages Whisper may hear: voice_service.languages (rules.json) or voice_languages (default en + fa),
    plus stt_lang and the language the user asked Alf to talk in."""
    from . import lang  # pylint: disable=import-outside-toplevel
    langs = [str(x).strip().lower() for x in (svc_cfg.get("languages") or []) if str(x).strip()] or lang.stt_languages()
    for extra in (CFG.get("stt_lang"), CFG.get("reply_lang")):
        if extra in ("en", "fa") or (extra and extra == CFG.get("stt_lang")):
            if extra not in langs: langs.append(extra)
    return langs


def _hint(wake_words):
    # biases Whisper towards the wake word and the names people say to Alf ("port on email" -> "Proton Mail")
    return ", ".join(w.capitalize() for w in wake_words) + ". Chrome, Firefox, Safari, Gmail, Proton Mail, Outlook, LinkedIn, YouTube."


def _log_heard(text, verdict):
    try:
        f = settings.global_dir() / "voice.log"
        f.parent.mkdir(parents=True, exist_ok=True)
        t = media._LAST_REC  # pylint: disable=protected-access
        timing = f"  [rec {t.get('secs', '?')}s {t.get('reason', '?')}, stt {t.get('stt', '?')}s/{t.get('passes', '?')}]" if t else ""
        with f.open("a", encoding="utf-8") as fh: fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  {verdict:<14} {text}{timing}\n")
    except OSError: pass


def _capture_camera_with_notice(prompt=""):
    print("  📷 Camera active — I can see you.")
    fd, name = tempfile.mkstemp(prefix="alf_camera_", suffix=".jpg")   # one frame per request: parallel requests never read each other's photo
    os.close(fd); img = Path(name)
    try:
        camera.capture_frame(img)
        print("  📷 captured a frame")
        return camera.observe_user_camera(img, prompt)
    finally: img.unlink(missing_ok=True)


# ---------------------------------------------------------------- parallel requests, one voice, permission by voice
_JOBS = {"running": {}, "ids": itertools.count(1)}       # wake-word requests being worked on right now (id -> command)
_JOBS_LOCK = threading.Lock()
_SPEECH = threading.RLock()                                # one sentence at a time: parallel answers never talk over each other
_TL = threading.local()                                    # .voice = True in a service task thread: permission is asked out loud
_CONFIRMS = queue.Queue()                                  # permission questions waiting for the main (microphone) loop
_INTERRUPT = threading.Event()                             # stops the current wake-word listen so a question can be asked


def _fa(text=""):
    return bool(re.search(r"[\u0600-\u06FF]", text or "")) or CFG.get("reply_lang") == "fa"


def _say_aloud(text, wait=True):
    with _SPEECH:
        media.wait_speaking()
        media.speak(text, wait=wait)


class _AnyEvent:   # pylint: disable=too-few-public-methods
    def __init__(self, *events): self.events = events
    def is_set(self): return any(e.is_set() for e in self.events)


_YES = re.compile(r"^(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it|allow it|allowed|approve|approved|confirm|confirmed|please do|"
                  r"بله|آره|باشه|انجام بده|اجازه می\s?‌?دم|مجازی|حتما|بفرمایید)(?: (?:please|go ahead|do it|alf|alfi|لطفا|انجام بده|بکن|حتما))*$", re.I)
_NO = re.compile(r"\b(no|nope|not|don'?t|do not|cancel|stop|deny|never|wait|n't)\b|n't\b|^نه|\sنه\b|خیر|نکن|نده|لغو|اجازه نمی|نمی\s?‌?خوام|صبر کن", re.I)


def parse_yes_no(text):
    """True only for a short, clear yes; False for anything with a no / not; None when unclear (= not allowed).
    'I'm not sure', 'do not allow it', 'not okay' are NOT a yes."""
    t = re.sub(r"[\s,.!?؟،]+", " ", str(text or "")).strip().lower()
    if not t: return None
    if _NO.search(t): return False
    if len(t.split()) <= 4 and _YES.match(t): return True
    return None


def _voice_confirm(msg):
    """confirm() hook: inside a voice-service task, ask out loud and wait for yes / no (the main loop owns the microphone)."""
    if not getattr(_TL, "voice", False): return None
    if _SERVICE.get("state") == "stopped": return False      # nobody can answer any more: not allowed (never fall through to auto-approve)
    item = {"msg": str(msg), "ev": threading.Event(), "ans": False, "fa": getattr(_TL, "fa", False)}
    _CONFIRMS.put(item)
    if threading.current_thread() is _SERVICE.get("loop_thread"):
        _serve_confirms(_SERVICE.get("cfg") or {})           # non-parallel mode: this thread owns the microphone, ask right here
    else:
        _INTERRUPT.set()
        item["ev"].wait(120)                               # no answer = not allowed
    return item["ans"]


core.CONFIRM_HOOKS.append(_voice_confirm)


def _voice_ask(question):
    """ask_user hook: inside a voice-service task the question is asked out loud and the spoken answer returned."""
    if not getattr(_TL, "voice", False): return None
    if _SERVICE.get("state") == "stopped": return ""
    item = {"ask": True, "msg": str(question), "ev": threading.Event(), "ans": "", "fa": getattr(_TL, "fa", False)}
    _CONFIRMS.put(item)
    if threading.current_thread() is _SERVICE.get("loop_thread"): _serve_confirms(_SERVICE.get("cfg") or {})
    else:
        _INTERRUPT.set(); item["ev"].wait(120)
    return item["ans"]


core.ASK_HOOKS.append(_voice_ask)


def _serve_question(item, cfg_svc):
    q = re.sub(r"\s+", " ", item["msg"]).strip()
    print(f"❓ {q}", flush=True)
    try:
        _say_aloud(q)
        heard = _next_heard(15, _languages(cfg_svc), _hint(rules.load_rules().get("wake_words") or ["alf", "alfi"]), since=time.time())
        ans = extract_wake_command(heard.get("text", ""), None)[1] or heard.get("text", "")
    except Exception as e:
        ui_warn(f"could not hear the answer ({e})"); ans = ""
    _log_heard(ans, "answer")
    print(f"  ↳ {ans or '(no answer)'}", flush=True)
    item["ans"] = ans
    item["ev"].set()


def _serve_confirms(cfg_svc):
    """Ask each pending permission question out loud and listen for the answer (runs in the microphone loop)."""
    while not _CONFIRMS.empty():
        item = _CONFIRMS.get()
        if item.get("ask"):
            _serve_question(item, cfg_svc); continue
        full = re.sub(r"\s+", " ", item["msg"]).strip()
        short = full if len(full) <= 180 else full[:170].rsplit(" ", 1)[0] + (" … جزئیات روی صفحه" if item["fa"] else " … full details are on screen")
        q = (f"برای این کار اجازه می‌خواهم: {short}. انجام بدهم؟ بگو بله یا نه." if item["fa"]
             else f"I need your permission: {short}. Should I go ahead? Say yes or no.")
        print(f"🔐 Permission needed — full action:\n   {full}", flush=True)       # the whole action is always on screen
        ans = None
        try:
            for attempt in range(2):
                _say_aloud(q if attempt == 0 else ("بله یا نه؟" if item["fa"] else "Yes or no?"))
                heard = _next_heard(8, _languages(cfg_svc), since=time.time()).get("text", "").strip()   # only what is said after the question
                _log_heard(heard, "permission answer")
                ans = parse_yes_no(heard)
                if ans is not None: break
        except Exception as e:                             # the mic failed: the answer is "no", the service keeps running
            ui_warn(f"could not hear the answer ({e}); not allowed")
            ans = False
        item["ans"] = bool(ans)
        print("  " + ("✅ allowed" if ans else "⛔ not allowed" + (" (no clear yes)" if ans is None else "")), flush=True)
        item["ev"].set()


def _prepare_wake(cmd, tone, use_cam, cfg_svc):
    """Everything that needs the microphone: a bare call ('Alfi' -> 'Yes?'), stop, bare 'open camera'.
    Returns (status, cmd, tone, cam_needed); status is 'run', 'stop' or 'listening'."""
    followup_secs = int(cfg_svc.get("followup_seconds", 10) or 10)
    wake_words = rules.load_rules().get("wake_words")
    tries = 0
    while is_just_a_call(cmd, wake_words):
        if tries >= 2:
            print("  (no request heard — say my name again when you need me)")
            return "listening", cmd, tone, False
        fa = _fa(cmd)
        prompt = ("بله؟" if fa else "Yes?") if tries == 0 else ("بفرمایید، گوش می‌دهم." if fa else "I'm listening.")
        if not (_EAR["on"] and not _EAR["q"].empty()):          # you already went on talking: no need to ask "Yes?"
            print(f"🔊 {prompt}")
            _say_aloud(prompt)
        follow = _next_heard(followup_secs, _languages(cfg_svc), _hint(wake_words or ["alf", "alfi"]), since=time.time() - 20)
        heard = follow.get("text", "").strip()
        tone = follow.get("tone", "") or tone
        tries += 1
        if not heard: continue
        _log_heard(heard, "follow-up")
        matched, rest = extract_wake_command(heard, wake_words)
        cmd = rest if matched else heard            # "Alfie, what time is it" -> "what time is it"; "Alfie" -> ask again

    if cmd.strip().lower().rstrip(".!?") in ("stop service", "exit service", "quit service", "stop listening") or \
            re.search(r"سرویس رو (خاموش|متوقف) کن|گوش نده", cmd):
        _say_aloud("سرویس را متوقف می‌کنم. خداحافظ." if _fa(cmd) else "Stopping voice service. Goodbye.")
        return "stop", cmd, tone, False

    cam_needed = use_cam or (bool(cfg_svc.get("open_camera_on_camera_command", True)) and wants_camera(cmd))
    if cam_needed and is_bare_camera_open(cmd):
        print("📷 Opening camera — I can see you. Speak your order now.")
        _say_aloud("Camera is open and I can see you. Speak your order now.")
        follow = _next_heard(max(followup_secs, 10), _languages(cfg_svc), since=time.time())
        if follow.get("text"):
            cmd = follow["text"]
            tone = follow.get("tone", "") or tone
    return "run", cmd, tone, cam_needed


def _execute(cmd, tone, cam_needed, cfg_svc, job_id=None):
    """Work on one request and speak the answer (runs in its own thread when several requests overlap)."""
    speak_replies = bool(cfg_svc.get("speak_replies", True))
    _TL.voice, _TL.fa = True, _fa(cmd)
    obs = ""
    if cam_needed:
        try:
            obs = _capture_camera_with_notice(cmd)
        except Exception as e:
            ui_warn(f"camera skipped: {e}")
    task = _build_service_prompt(cmd, cam_obs=obs, voice_tone=tone)
    try:
        note = preflight(cmd)
        reply = "cancelled" if note is None else tasks.run(task + note, cmd)      # every wake-word command is its own task session
    except Exception as e:
        reply = f"⛔ {type(e).__name__}: {e}"
    finally:
        _TL.voice = False
        if job_id is not None:
            with _JOBS_LOCK: _JOBS["running"].pop(job_id, None)
    tag = f" (request #{job_id}: {cmd[:50]})" if job_id is not None else ""
    with _SPEECH:                                              # the answer is printed and spoken together, one task at a time
        media.wait_speaking()
        ui_answer(reply)
        print(f"  ✓ Confirmed: your request has been responded to{tag}.", flush=True)
        if speak_replies:
            media.speak(reply, wait=True)                      # the answer only; then silent standby until its name is called
    return reply


def _handle_wake_utterance(cmd, tone, use_cam, cfg_svc, background=False):
    """One wake-word request: ask what's needed by voice, acknowledge, then work on it — in the background when
    background=True, so Alf keeps listening and can take another request at the same time."""
    status, cmd, tone, cam_needed = _prepare_wake(cmd, tone, use_cam, cfg_svc)
    if status != "run": return status
    print(f"🎙️  [wake] {cmd}")
    if tone:
        print(f"  🎭 voice cues: {tone}")
    with _JOBS_LOCK: busy = list(_JOBS["running"].values())
    fa = _fa(cmd)
    ack = (("باشه، این رو هم انجام می‌دهم." if fa else "Got it, I'll work on that too.") if busy
           else ("باشه، فهمیدم." if fa else "Got it."))
    print(f"🔊 {ack} (voice received — working on your request" + (f"; also still on: {'; '.join(b[:40] for b in busy)}" if busy else "") + ")")
    if cfg_svc.get("speak_replies", True) and cfg_svc.get("acknowledge", True):
        _say_aloud(ack, wait=not background)                   # a short "caught it"; the answer follows, then silent standby
    ui_ack()
    if not background:
        prev_service_mode, prev_yes = CFG.get("service_mode", False), CFG.get("yes", False)
        CFG["service_mode"] = True
        if rules.load_rules().get("constraints", {}).get("never_auto_approve_in_service", True): CFG["yes"] = False
        try: _execute(cmd, tone, cam_needed, cfg_svc)
        finally: CFG["service_mode"], CFG["yes"] = prev_service_mode, prev_yes
        return "listening"
    job_id = next(_JOBS["ids"])
    with _JOBS_LOCK: _JOBS["running"][job_id] = cmd
    threading.Thread(target=_execute, args=(cmd, tone, cam_needed, cfg_svc, job_id), daemon=True, name=f"alf-voice-task-{job_id}").start()
    return "listening"


# ---------------------------------------------------------------- continuous listening
_EAR_ENABLED = True       # record continuously in a background thread (tests switch it off and feed listen_with_cues instead)
_EAR = {"q": queue.Queue(), "thread": None, "on": False}
_REAL_LISTEN = media.listen_with_cues


def _ear_loop(stop_ev, avoid_collision, foreground):
    """Keeps the microphone open between utterances: each one is queued while earlier ones are still being transcribed,
    so 'Alfi' said while Alf is busy understanding something else is never lost."""
    last_check, yielded, q = 0.0, False, _EAR["q"]
    while not stop_ev.is_set():
        if media.is_speaking():
            stop_ev.wait(0.1); continue                         # never record Alf's own voice
        if avoid_collision and time.time() - last_check > 20:   # another app (a call, dictation) may want the microphone
            stop_ev.wait(1.6); last_check = time.time()          # our own recorder must be closed for a moment to see that
            if media.is_mic_busy_by_other():
                _SERVICE["state"] = "mic_busy"
                if foreground and not yielded:
                    print("  ⏸ microphone is in use by another app (a call, dictation, a browser tab, another Alf…) — waiting until it's free", flush=True)
                yielded = True; last_check = 0.0; stop_ev.wait(1.2); continue
            if yielded and foreground: print("  ▶ microphone is free again — resuming wake-word listening", flush=True)
            yielded = False
        media.SPEECH_STARTED.clear()
        try:
            path = media.record_utterance(silence_sec=max(media.voice_silence_sec(), 0.9), start_timeout_sec=15,
                                          stop_event=_AnyEvent(stop_ev, media.SPEECH_STARTED))
        except Exception as e:
            if foreground: ui_warn(f"service mic pause: {e}")
            stop_ev.wait(2.0); continue
        if not path: continue
        if media.SPEECH_STARTED.is_set():                       # Alf started talking during it: that recording has its voice
            media.discard_utterance(path); continue
        q.put((path, time.time(), dict(media._LAST_REC)))  # pylint: disable=protected-access
        while q.qsize() > 4:                                    # far behind: drop the oldest
            try: media.discard_utterance(q.get_nowait()[0])
            except queue.Empty: break


def _drain_ear():
    while True:
        try: media.discard_utterance(_EAR["q"].get_nowait()[0])
        except queue.Empty: return


def _next_heard(timeout, languages, hint="", accept=None, since=0.0):
    """The next thing the user says (transcribed). With continuous listening it comes from the queue; utterances that ended
    before `since` are skipped (a permission answer must be said AFTER the question). Returns {'text': ...} ('' = nothing)."""
    if not _EAR["on"]:
        return media.listen_with_cues(seconds=0, auto_stop=True, start_timeout_sec=timeout, quiet=True, stdin_stop=False,
                                      languages=languages, hint=hint)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try: path, ended, timing = _EAR["q"].get(timeout=0.25)
        except queue.Empty: continue
        try:
            if ended < since: continue
            res = media.transcribe_utterance(path, hint=hint, languages=languages, accept=accept)
            media._LAST_REC.update({k: v for k, v in timing.items() if k in ("secs", "reason", "speech")})  # pylint: disable=protected-access
            return res
        finally: media.discard_utterance(path)
    return {"text": "", "tone": ""}


def run_service(stop_event=None, use_cam=False, foreground=True):
    """Run the always-on wake-word ('alf' / 'alfi') voice + camera service."""
    media.ensure_stt_ready()
    media.tts.preload()
    stop_ev = stop_event or _SERVICE["stop"]
    stop_ev.clear()
    _SERVICE["cam"] = use_cam
    _SERVICE["state"] = "listening"
    cfg = rules.load_rules()
    svc_cfg = cfg.get("voice_service") or {}
    _SERVICE["loop_thread"], _SERVICE["cfg"] = threading.current_thread(), svc_cfg
    wake_words = cfg.get("wake_words") or ["alf", "alfi"]
    chunk_secs = max(int(svc_cfg.get("chunk_seconds", 3) or 3), 2)
    avoid_collision = bool(svc_cfg.get("avoid_mic_collision", True))
    require_wake = bool(svc_cfg.get("require_wake_word", True))
    show_heard = bool(svc_cfg.get("show_heard", True))
    langs, hint = _languages(svc_cfg), _hint(wake_words)
    accept = (lambda t: extract_wake_command(t, wake_words)[0]) if require_wake else None
    window = float(svc_cfg.get("conversation_seconds", 0) or 0)    # opt-in: after an answer, accept speech without the name for this long
    convo_until = 0.0
    parallel = bool(svc_cfg.get("parallel", True))                  # keep listening while requests are worked on
    prev_mode = (CFG.get("service_mode", False), CFG.get("yes", False))
    CFG["service_mode"] = True
    if cfg.get("constraints", {}).get("never_auto_approve_in_service", True): CFG["yes"] = False   # always ask (by voice) first

    if foreground:
        print(f"🟢 Alf always-on service started (wake words: {', '.join(wake_words)} | camera: {'always' if use_cam else 'on demand'})")
        print("   Avoids microphone collisions with other apps automatically. Press Ctrl+C to stop.", flush=True)
        print(f"   Languages: {', '.join(langs)} (rules.json voice_service.languages)" + ("" if media._webrtc_vad() else  # pylint: disable=protected-access
              " | tip: /install webrtcvad ignores music and TV better"), flush=True)
        name, name2 = wake_words[0].capitalize(), wake_words[-1].capitalize()
        print(f"\n   How to talk to me — I stay silent until you call my name:\n"
              f"     • \"{name}, open Chrome\"  ·  \"{name2}, what time is it in the US?\"  ·  \"الف، کروم رو باز کن\"\n"
              f"     • just \"{name2}\" → I say \"Yes?\" and wait {int(svc_cfg.get('followup_seconds', 10) or 10)} s for your request\n"
              f"     • I answer in the language you speak; \"{name}, speak Persian\" / \"{name}, answer in English\" switches\n"
              f"     • \"{name}, stop service\" stops me  ·  speech without my name is ignored (logged in ~/.alf/voice.log)\n", flush=True)
        if svc_cfg.get("speak_replies", True):
            media.speak("سلام، من الف هستم. هر وقت کاری داشتی، اسمم را صدا بزن." if CFG.get("reply_lang") == "fa"
                        else "Alf is online. Just say Alf, then what you need.", wait=True)

    yielded_msg = False
    announced_listen = False
    busy_ticks = 0
    # continuous listening needs the real microphone: when listen_with_cues is replaced (tests feed it), keep the old loop
    _EAR["on"] = bool(_EAR_ENABLED and svc_cfg.get("continuous_listening", True) and media.listen_with_cues is _REAL_LISTEN)
    if _EAR["on"]:
        _drain_ear()
        _EAR["thread"] = threading.Thread(target=_ear_loop, args=(stop_ev, avoid_collision, foreground), daemon=True, name="alf-ear")
        _EAR["thread"].start()
    try:
        while not stop_ev.is_set():
            if not _EAR["on"] and avoid_collision and media.is_mic_busy_by_other():
                _SERVICE["state"] = "mic_busy"
                announced_listen = False
                busy_ticks += 1
                if foreground and not yielded_msg and busy_ticks >= 2:          # a blip right after our own recording is not "another app"
                    print("  ⏸ microphone is in use by another app (a call, dictation, a browser tab, another Alf…) — waiting until it's free", flush=True)
                    yielded_msg = True
                stop_ev.wait(1.2)
                continue
            busy_ticks = 0
            if yielded_msg:
                if foreground: print("  ▶ microphone is free again — resuming wake-word listening", flush=True)
                yielded_msg = False

            try: _serve_confirms(svc_cfg)               # a running request is waiting for your yes / no
            except Exception as e: ui_warn(f"permission question failed: {e}")
            while not _EAR["on"] and media.is_speaking() and not stop_ev.is_set() and _CONFIRMS.empty():
                stop_ev.wait(0.2)                       # don't listen while Alf talks: it would hear itself
            in_convo = time.time() < convo_until
            _SERVICE["state"] = "listening"
            if foreground and in_convo and not announced_listen:
                print(f"🎙️  Listening (no need to say '{wake_words[0]}' for {int(convo_until - time.time())} s)...", flush=True)
                announced_listen = True
            if foreground and not announced_listen:
                print(f"🎙️  Listening for {' / '.join(wake_words)}...", flush=True)
                announced_listen = True
            if _EAR["on"]:
                try: path, ended, timing = _EAR["q"].get(timeout=0.5)
                except queue.Empty: continue
                try:
                    heard_info = media.transcribe_utterance(path, hint=hint, languages=langs,
                                                            accept=None if time.time() < convo_until else accept)
                    media._LAST_REC.update({k: v for k, v in timing.items() if k in ("secs", "reason", "speech")})  # pylint: disable=protected-access
                except Exception as e:
                    ui_warn(f"could not transcribe: {e}"); continue
                finally: media.discard_utterance(path)
                in_convo = ended < convo_until
            else:
              media.SPEECH_STARTED.clear()
              try:
                heard_info = media.listen_with_cues(
                    seconds=0,
                    auto_stop=True,
                    silence_sec=max(media.voice_silence_sec(), 0.9),   # 'Alf ... open chrome': a short pause after the name must not split it
                    max_seconds=None,          # the voice_max_seconds setting
                    start_timeout_sec=max(1, min(15, convo_until - time.time())) if in_convo else max(chunk_secs, 15),
                    hint=hint, languages=langs, accept=None if in_convo else accept,
                    quiet=True,
                    stdin_stop=False,
                    stop_event=_AnyEvent(stop_ev, _INTERRUPT, media.SPEECH_STARTED),   # Alf started talking: stop, it would hear itself
                )
              except KeyboardInterrupt:
                break
              except Exception as e:
                _SERVICE["state"] = f"waiting ({type(e).__name__})"
                announced_listen = False
                if foreground: ui_warn(f"service mic pause: {e}")
                stop_ev.wait(2.0)
                continue
              if _INTERRUPT.is_set():                     # a permission question cut this listen short: ask it first
                _INTERRUPT.clear(); announced_listen = False
                continue

            heard = heard_info.get("text", "").strip()
            tone = heard_info.get("tone", "")
            if (not _EAR["on"] and media.SPEECH_STARTED.is_set()) or (heard and media.is_own_echo(heard)):
                if heard: _log_heard(heard, "own voice")
                announced_listen = False
                continue                                # Alf's own answer came back through the microphone
            if heard_info.get("ignored"):
                _log_heard(heard, heard_info["ignored"])
                if foreground and show_heard:
                    print(f"  · ignored {heard_info['ignored']}" + (f': "{heard[:60]}"' if heard else "") + f" — say '{wake_words[0]}' first", flush=True)
                continue
            if not heard:
                if in_convo and time.time() >= convo_until: announced_listen = False
                continue
            _log_heard(heard, "conversation" if in_convo else "wake")
            if foreground and CFG.get("voice_timing", True):
                t = media._LAST_REC  # pylint: disable=protected-access
                print(f"  ⏱ heard in {t.get('secs', '?')}s (ended: {t.get('reason', '?')}), understood in {t.get('stt', '?')}s"
                      f" ({t.get('passes', '?')} pass{'es' if t.get('passes') != 1 else ''})", flush=True)

            if in_convo:
                matched, rest = extract_wake_command(heard, wake_words)
                cmd = rest if matched else heard
            elif require_wake:
                matched, cmd = extract_wake_command(heard, wake_words)
                if not matched:
                    continue
            else:
                cmd = heard

            _SERVICE["state"] = "processing"
            _SERVICE["last_wake"] = cmd or "(wake word)"
            announced_listen = False
            try:
                status = _handle_wake_utterance(cmd, tone, use_cam, svc_cfg, background=parallel)
                if status == "stop":
                    stop_ev.set()
                    break
                convo_until = time.time() + window if status == "listening" and window > 0 else 0.0
            except KeyboardInterrupt:
                break
            except Exception as e:
                ui_warn(f"service task error: {e}")
    finally:
        _SERVICE["state"] = "stopped"
        stop_ev.set()                                   # also stops the recorder thread
        if _EAR["thread"] is not None: _EAR["thread"].join(timeout=20)
        _EAR["on"], _EAR["thread"] = False, None
        _drain_ear()
        while not _CONFIRMS.empty():                    # nobody is listening any more: pending questions are answered "no"
            item = _CONFIRMS.get(); item["ans"] = False; item["ev"].set()
        busy = [t for t in threading.enumerate() if t.name.startswith("alf-voice-task-")]
        if busy and foreground: print(f"  ⏳ finishing {len(busy)} running request(s)… (Ctrl+C to quit now)", flush=True)
        try:
            for t in busy: t.join(timeout=60)
        except KeyboardInterrupt:
            pass
        still = [t for t in busy if t.is_alive()]
        # a request still running must never inherit auto-approve: keep "always ask" until the process ends
        CFG["service_mode"], CFG["yes"] = (True, False) if still else prev_mode
        if foreground:
            print("🔴 Alf service stopped.", flush=True)


def start_background_service(use_cam=False):
    if _SERVICE["thread"] is not None and _SERVICE["thread"].is_alive():
        return "Alf background service is already running."
    media.ensure_stt_ready()
    media.tts.preload()
    _SERVICE["stop"].clear()
    t = threading.Thread(target=run_service, kwargs={"stop_event": _SERVICE["stop"], "use_cam": use_cam, "foreground": False}, daemon=True, name="alf-voice-service")
    _SERVICE["thread"] = t
    t.start()
    w = ", ".join(rules.load_rules().get("wake_words") or ["alf", "alfi"])
    return f"🟢 Alf background voice service started (wake words: {w}; yields automatically when mic is busy)."


def stop_background_service():
    _SERVICE["stop"].set()
    t = _SERVICE.get("thread")
    if t is not None and t.is_alive():
        t.join(timeout=5)
    _SERVICE["state"] = "stopped"
    return "🔴 Alf background voice service stopped."


def launchd_plist_path():
    return Path.home() / "Library" / "LaunchAgents" / "com.alf.voice.plist"


def install_launchd_service(use_cam=False):
    if sys.platform != "darwin":
        return "LaunchAgent installation is macOS-only; on Linux run: alf --service"
    plist = launchd_plist_path()
    if not confirm(f"Install macOS LaunchAgent at {plist} so Alf runs at login?"):
        return "denied by user"
    args = [sys.executable, "-m", "alf", "--service", "-w", str(core.ROOT)]
    if use_cam: args.append("--camera")
    log_out = settings.global_dir() / "service.log"
    log_err = settings.global_dir() / "service.err.log"
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        '  <key>Label</key><string>com.alf.voice</string>\n'
        '  <key>ProgramArguments</key><array>\n'
        + "".join(f"    <string>{a}</string>\n" for a in args)
        + '  </array>\n'
        '  <key>RunAtLoad</key><true/>\n'
        '  <key>KeepAlive</key><true/>\n'
        f'  <key>StandardOutPath</key><string>{log_out}</string>\n'
        f'  <key>StandardErrorPath</key><string>{log_err}</string>\n'
        '</dict></plist>\n'
    )
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_text(xml, encoding="utf-8")
    subprocess.run(["launchctl", "unload", str(plist)], capture_output=True, check=False)
    r = subprocess.run(["launchctl", "load", str(plist)], capture_output=True, text=True, check=False)
    return f"installed and loaded {plist}" if r.returncode == 0 else f"wrote {plist} (launchctl note: {r.stderr.strip() or 'run launchctl load'})"


def uninstall_launchd_service():
    plist = launchd_plist_path()
    if not plist.is_file():
        return f"no LaunchAgent found at {plist}"
    if not confirm(f"Remove macOS LaunchAgent {plist}?"):
        return "denied by user"
    subprocess.run(["launchctl", "unload", str(plist)], capture_output=True, check=False)
    plist.unlink(missing_ok=True)
    return f"uninstalled {plist}"


def _service_cmd(arg):
    parts = arg.split()
    sub = parts[0].lower() if parts else "status"
    use_cam = "--cam" in parts or "--camera" in parts
    if sub == "start":
        try: print(start_background_service(use_cam=use_cam))
        except Exception as e: print(f"❌ {e}")
    elif sub == "stop":
        print(stop_background_service())
    elif sub == "install":
        print(install_launchd_service(use_cam=use_cam))
    elif sub == "uninstall":
        print(uninstall_launchd_service())
    elif sub == "status":
        running = _SERVICE["thread"] is not None and _SERVICE["thread"].is_alive()
        w = ", ".join(rules.load_rules().get("wake_words") or ["alf", "alfi"])
        print(f"service: {'running' if running else 'stopped'} ({_SERVICE['state']}) | wake words: {w} | cam: {_SERVICE['cam']} | mic busy: {media.is_mic_busy_by_other()}")
        if launchd_plist_path().is_file():
            print(f"launchd: installed ({launchd_plist_path()})")
    else:
        print("usage: /service [status] | /service start [--cam] | /service stop | /service install [--cam] | /service uninstall")


COMMANDS["/service"] = _service_cmd
