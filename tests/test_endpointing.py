import array, io, random, unittest
from unittest import mock

FRAME = 480   # 30 ms @ 16 kHz


def tone(level, frames, seed=1):
    rnd = random.Random(seed)
    return [array.array("h", [int(level * (1 if (i // 8) % 2 else -1) + rnd.randint(-level // 10 - 1, level // 10 + 1)) for i in range(FRAME)]).tobytes()
            for _ in range(frames)]


def noise(level, frames, seed=2):
    rnd = random.Random(seed)
    return [array.array("h", [rnd.randint(-level, level) for _ in range(FRAME)]).tobytes() for _ in range(frames)]


def run(ep, frames):
    for i, f in enumerate(frames, 1):
        if ep.feed(f): return i
    return None


class EndpointerTest(unittest.TestCase):
    def setUp(self):
        from alf import media
        self.E = media.Endpointer

    def test_short_command_ends_soon_after_the_pause(self):
        ep = self.E(silence_sec=0.8)
        frames = noise(30, 20) + tone(1500, 30) + noise(30, 100)      # 0.6 s quiet, 0.9 s "open chrome", then silence
        stop = run(ep, frames)
        self.assertEqual(ep.reason, "end of speech")
        pause = (stop - 50) * 0.03
        self.assertLess(pause, 0.8)                                   # short commands end after ~0.7 s, not 25 s
        self.assertGreater(pause, 0.5)

    def test_mid_sentence_pause_does_not_cut_the_user_off(self):
        ep = self.E(silence_sec=0.8)
        frames = noise(30, 20) + tone(1500, 60) + noise(30, 15) + tone(1500, 60) + noise(30, 100)   # 0.45 s pause in the middle
        stop = run(ep, frames)
        self.assertGreater(stop, 20 + 60 + 15 + 60)

    def test_long_dictation_tolerates_thinking_pauses(self):
        ep = self.E(silence_sec=0.8)
        frames = noise(30, 20) + tone(1500, 220) + noise(30, 30) + tone(1500, 30) + noise(30, 100)   # 0.9 s pause after 6.6 s speech
        stop = run(ep, frames)
        self.assertGreater(stop, 20 + 220 + 30 + 30)

    def test_steady_background_noise_is_not_speech(self):
        ep = self.E(silence_sec=0.8)
        frames = noise(400, 20) + tone(3000, 30, seed=3) + noise(400, 100)   # fan/TV hum around the command
        run(ep, frames)
        self.assertEqual(ep.reason, "end of speech")

    def test_click_in_the_pause_does_not_restart_it_and_clicks_are_not_speech(self):
        ep = self.E(silence_sec=0.8)
        frames = noise(30, 20) + tone(1500, 30) + noise(30, 10) + tone(3000, 1) + noise(30, 100)
        stop = run(ep, frames)
        self.assertLess((stop - 50) * 0.03, 0.85)
        ep2 = self.E(silence_sec=0.8, start_timeout_sec=2)
        run(ep2, noise(30, 20) + tone(3000, 1) + noise(30, 80))
        self.assertFalse(ep2.started); self.assertEqual(ep2.reason, "no speech")

    def test_length_cap_and_trim(self):
        ep = self.E(silence_sec=0.8, max_speech_sec=2)
        run(ep, noise(30, 20) + tone(1500, 200))
        self.assertEqual(ep.reason, "max length")
        ep = self.E(silence_sec=0.8)
        frames = noise(30, 40) + tone(1500, 30) + noise(30, 100)
        stop = run(ep, frames)
        kept = ep.trim(frames[:stop])
        self.assertLess(len(kept), stop - 20)                      # leading silence trimmed (pre-roll kept)
        self.assertGreaterEqual(len(kept), 30)

    def test_record_vad_returns_quickly_after_speech(self):
        from alf import media
        frames = noise(30, 20) + tone(1500, 30) + noise(30, 300)     # 9 s of trailing silence available
        proc = mock.MagicMock(); proc.stdout = io.BytesIO(b"".join(frames)); proc.communicate.return_value = (b"", b"")
        with mock.patch("subprocess.Popen", return_value=proc), mock.patch.object(media, "_webrtc_vad", return_value=None), \
             mock.patch("wave.open"):
            self.assertTrue(media._record_vad("x.wav", [], silence_sec=0.8, quiet=True, stdin_stop=False))
        self.assertLess(proc.stdout.tell() / 960, 20 + 30 + 30)    # stopped reading ~0.7 s after the speech


if __name__ == "__main__":
    unittest.main()


class WakeTranscriptionTest(unittest.TestCase):
    def setUp(self):
        from alf import media, service
        self.m, self.s = media, service

    def test_hallucinations_are_rejected(self):
        h = self.m.is_hallucination
        self.assertTrue(h("The old body that is new. " * 12))
        self.assertTrue(h("Thank you."))
        self.assertTrue(h("..."))
        self.assertFalse(h("Alf, open chrome and start sending mail"))
        self.assertFalse(h("الف، کروم رو باز کن"))

    def test_wrong_language_guess_is_retried_in_your_languages(self):
        outputs = {"": ("まっすー", "ja"), "en": ("Alf, open Chrome.", "en")}
        def fake(p, lang="", prompt=""):
            text, detected = outputs[lang]; self.m._LAST_STT["language"] = detected; return text
        accept = lambda t: self.s.extract_wake_command(t, ["alf", "alfi"])[0]
        with mock.patch.object(self.m, "transcribe_file", side_effect=fake):
            self.assertEqual(self.m._transcribe_best("x.wav", "", "Alf, Alfi.", ["en"], accept), ("Alf, open Chrome.", "en", True))
            outputs["en"] = ("Turn the music down.", "en")
            text, _, ok = self.m._transcribe_best("x.wav", "", "Alf, Alfi.", ["en"], accept)
        self.assertFalse(ok); self.assertEqual(text, "Turn the music down.")

    def test_persian_wake_word(self):
        self.assertEqual(self.s.extract_wake_command("الف، کروم رو باز کن", ["alf", "alfi"]), (True, "کروم رو باز کن"))

    def test_service_reports_ignored_speech_instead_of_staying_silent(self):
        import threading
        stop = threading.Event(); calls = []
        def fake_listen(**kw):
            calls.append(kw)
            if len(calls) > 1: stop.set(); return {"text": "", "tone": ""}
            return {"text": "turn the music down", "tone": "", "ignored": "no wake word"}
        with mock.patch.object(self.m, "ensure_stt_ready"), mock.patch.object(self.m, "is_mic_busy_by_other", return_value=False), \
             mock.patch.object(self.m, "listen_with_cues", side_effect=fake_listen), mock.patch.object(self.m, "speak"), \
             mock.patch.object(self.s, "_log_heard"), mock.patch("builtins.print") as pr, \
             mock.patch.object(self.s, "_handle_wake_utterance") as handle:
            self.s.run_service(stop_event=stop, foreground=True)
        handle.assert_not_called()
        self.assertTrue(any("ignored no wake word" in str(c) for c in pr.call_args_list))
        self.assertEqual(calls[0]["languages"], ["en", "fa"]); self.assertTrue(calls[0]["hint"].startswith("Alf"))
        self.assertGreaterEqual(calls[0]["silence_sec"], 0.9)


class WakeCallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib
        cls.s = importlib.import_module("alf.service")

    def test_bare_calls_are_not_tasks(self):
        w = ["alf", "alfi"]
        for t in ("", "Alfie", "Alfie?", "alfi.", "hey", "are you there?", "Alf, Alfie", "سلام", "آلفی"):
            self.assertTrue(self.s.is_just_a_call(t, w), t)
        for t in ("what time is it in US?", "open chrome", "فارسی متوجه می شی؟"):
            self.assertFalse(self.s.is_just_a_call(t, w), t)

    def test_persian_ye_on_latin_name_is_a_wake_word(self):
        self.assertEqual(self.s.extract_wake_command("Alfی. فارسی متوجه می شی.", ["alf", "alfi"]), (True, "فارسی متوجه می شی."))
        self.assertEqual(self.s.extract_wake_command("Alfy, open chrome", ["alf", "alfi"]), (True, "open chrome"))

    def test_repeated_name_in_follow_up_asks_again_then_runs_real_request(self):
        from unittest import mock
        heard = iter([{"text": "Alfie?", "tone": ""}, {"text": "What time is it in US?", "tone": ""}])
        ran = []
        with mock.patch.object(self.s.media, "listen_with_cues", side_effect=lambda *a, **k: next(heard)), \
             mock.patch.object(self.s.media, "speak"), mock.patch.object(self.s.media, "wait_speaking"), \
             mock.patch.object(self.s, "preflight", return_value=""), mock.patch.object(self.s, "_log_heard"), \
             mock.patch.object(self.s.tasks, "run", side_effect=lambda task, cmd: ran.append(cmd) or "It is 9 AM."):
            status = self.s._handle_wake_utterance("", "", False, {"speak_replies": False})
        self.assertEqual(ran, ["What time is it in US?"])
        self.assertEqual(status, "listening")

    def test_whisper_credit_hallucinations_rejected(self):
        import importlib
        m = importlib.import_module("alf.media")
        self.assertTrue(m.is_hallucination("Редактор субтитров А.Семкин Корректор А.Егорова"))
        self.assertFalse(m.is_hallucination("What time is it in US?"))


class PersianAsEnglishTest(unittest.TestCase):
    def test_unsure_english_guess_is_retried_in_persian(self):
        import importlib
        from unittest import mock
        m = importlib.import_module("alf.media")
        outs = {"": ("Alf, Chrome Robosco.", "en", -0.66), "fa": ("الف کروم رو باز کن.", "fa", -0.25), "en": ("Alf, Chrome Robosco.", "en", -0.66)}

        def fake(p, language="", prompt=""):
            t, lang, lp = outs[language]
            m._LAST_STT.update(language=lang, logprob=lp); return t
        accept = lambda t: "alf" in t.lower() or "الف" in t
        with mock.patch.object(m, "transcribe_file", side_effect=fake):
            self.assertEqual(m._transcribe_best("x.wav", "", "Alf.", ["en", "fa"], accept), ("الف کروم رو باز کن.", "fa", True))
            outs[""] = ("Alf, open Chrome.", "en", -0.12)                     # confident English: one pass, kept
            self.assertEqual(m._transcribe_best("x.wav", "", "Alf.", ["en", "fa"], accept), ("Alf, open Chrome.", "en", True))

    def test_transliterated_persian_browser_command(self):
        import importlib
        b = importlib.import_module("alf.browser")
        self.assertEqual(b.parse_command("Chrome Robosco"), ("open", {"browser": "chrome", "url": ""}))
        self.assertEqual(b.parse_command("Kurum, Ro, Baaz, Korn"), ("open", {"browser": "chrome", "url": ""}))
        self.assertIsNone(b.parse_command("Chrome Roboscope tutorial"))

    def test_blocked_link_still_opens_the_browser(self):
        import importlib
        from unittest import mock
        b = importlib.import_module("alf.browser")
        with mock.patch.object(b, "launch", return_value="Google Chrome") as launch:
            out = b.open_browser("chrome", "chrome://settings/help")
        launch.assert_called_once_with("chrome", "")
        self.assertTrue(out.startswith("opened Google Chrome (did not open 'chrome://settings/help'"))


class ServiceParallelAndPermissionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib
        cls.s = importlib.import_module("alf.service")

    def test_second_request_is_acknowledged_and_runs_in_parallel(self):
        import threading
        import time
        from unittest import mock
        gate, started, spoken = threading.Event(), [], []

        def fake_run(task, cmd):
            started.append(cmd); gate.wait(5); return "done " + cmd
        with mock.patch.object(self.s.media, "speak", side_effect=lambda t, **_k: spoken.append(t)), \
             mock.patch.object(self.s.media, "wait_speaking"), mock.patch.object(self.s, "preflight", return_value=""), \
             mock.patch.object(self.s, "_log_heard"), mock.patch.object(self.s.tasks, "run", side_effect=fake_run):
            cfg = {"speak_replies": True}
            self.assertEqual(self.s._handle_wake_utterance("open chrome", "", False, cfg, background=True), "listening")
            t0 = time.time()
            while not started and time.time() - t0 < 5: time.sleep(0.02)
            self.s._handle_wake_utterance("what time is it", "", False, cfg, background=True)
            while len(started) < 2 and time.time() - t0 < 5: time.sleep(0.02)
            self.assertEqual(started, ["open chrome", "what time is it"])      # both running at once
            self.assertIn("Got it, I'll work on that too.", spoken)
            gate.set()
            for t in [t for t in threading.enumerate() if t.name.startswith("alf-voice-task-")]: t.join(5)
        self.assertIn("done open chrome", spoken); self.assertIn("done what time is it", spoken)

    def test_permission_is_asked_out_loud_from_a_task_thread(self):
        import threading
        from unittest import mock
        answers = iter([{"text": "hmm"}, {"text": "yes, go ahead"}])
        result = {}

        def task():
            self.s._TL.voice, self.s._TL.fa = True, False
            result["ok"] = self.s.core.confirm("Quit Google Chrome?")
        with mock.patch.object(self.s.media, "speak"), mock.patch.object(self.s.media, "wait_speaking"), \
             mock.patch.object(self.s, "_log_heard"), mock.patch.dict(self.s.CFG, {"yes": False}), \
             mock.patch.object(self.s.media, "listen_with_cues", side_effect=lambda **_k: next(answers)):
            self.s._SERVICE["state"] = "listening"
            t = threading.Thread(target=task); t.start()
            for _ in range(100):
                if not self.s._CONFIRMS.empty(): break
                t.join(0.02)
            self.assertTrue(self.s._INTERRUPT.is_set())                       # the wake-word listen is cut short
            self.s._INTERRUPT.clear()
            self.s._serve_confirms({})
            t.join(5)
            self.s._SERVICE["state"] = "stopped"
        self.assertTrue(result["ok"])

    def test_no_answer_means_not_allowed(self):
        self.assertTrue(self.s._NO.search("no, don't")); self.assertTrue(self.s._NO.search("نه، نکن"))
        self.assertTrue(self.s._YES.search("بله انجام بده")); self.assertFalse(self.s._YES.search("hmm"))


class BackgroundNoiseEndpointTest(unittest.TestCase):
    def _frame(self, level, speech=False, i=0):
        import array
        import math
        amp = level * (0.35 + 0.65 * abs(math.sin(i * 0.03 * math.pi * 5))) if speech else level
        return array.array("h", [int(amp * math.sin(k * 0.3) * 1.41) for k in range(480)]).tobytes()

    def _run(self, noise_after, ambient=None, lead=None):
        import importlib
        m = importlib.import_module("alf.media")
        ep = m.Endpointer(silence_sec=0.9, max_speech_sec=20, start_timeout_sec=15, ambient=ambient)
        frames = (lead if lead is not None else [self._frame(80) for _ in range(20)])
        start = len(frames)
        frames += [self._frame(1500, True, i) for i in range(40)] + [self._frame(noise_after) for _ in range(800)]
        for i, f in enumerate(frames):
            if ep.feed(f): break
        return ep.reason, (i - start - 40) * 0.03

    def test_steady_background_after_speech_still_ends_quickly(self):
        for noise in (80, 350, 600):
            reason, after = self._run(noise)
            self.assertEqual(reason, "end of speech", noise); self.assertLess(after, 2.0, noise)

    def test_talking_as_the_mic_opens_is_still_heard_with_known_room_level(self):
        talk_now = [self._frame(80) for _ in range(5)] + [self._frame(1500, True, i) for i in range(10)]   # speech inside calibration
        self.assertEqual(self._run(80, ambient=80, lead=talk_now)[0], "end of speech")

    def test_own_speech_is_not_another_app(self):
        import importlib
        from unittest import mock
        m = importlib.import_module("alf.media")
        with mock.patch.object(m, "is_speaking", return_value=True):
            self.assertFalse(m.is_mic_busy_by_other())


class OwnVoiceAndContextTest(unittest.TestCase):
    def test_own_answer_heard_back_is_recognised(self):
        import importlib, time as _t
        m = importlib.import_module("alf.media")
        m._SPOKEN.append((_t.time(), set(m._words("The setup_connection tool requires a valid preset. Please choose one"))))
        self.assertTrue(m.is_own_echo("The Setup Connection tool requires a valid preset."))
        self.assertFalse(m.is_own_echo("Alf, open LinkedIn in Safari"))

    def test_presence_check_is_a_call_not_a_task(self):
        from alf import service
        for t in ("are you hearing me?", "Can you hear me", "صدامو می‌شنوی؟"):
            self.assertTrue(service.is_just_a_call(t), t)
        self.assertFalse(service.is_just_a_call("can you hear me and open chrome"))

    def test_language_preference_note_is_not_injected(self):
        from alf import memory
        self.assertTrue(memory._LANG_PREF.search("User prefers responses in Persian"))
        self.assertFalse(memory._LANG_PREF.search("User's name is Amir"))

    def test_model_alias_routes_calls_to_bigger_context_variant(self):
        from unittest import mock
        from alf import core, ollama_ctx
        self.assertEqual(ollama_ctx.variant_name("qwen3:8b"), "qwen3:8b-alf")
        seen = {}
        fake = mock.MagicMock()
        fake.chat.completions.create = lambda **kw: seen.update(kw)
        core._aliased(fake)
        core.MODEL_ALIAS["qwen3:8b"] = "qwen3:8b-alf"
        try: fake.chat.completions.create(model="qwen3:8b", messages=[])
        finally: core.MODEL_ALIAS.pop("qwen3:8b", None)
        self.assertEqual(seen["model"], "qwen3:8b-alf")

    def test_small_ollama_context_creates_variant_after_permission(self):
        from unittest import mock
        from alf import core, ollama_ctx
        calls = []
        def api(path, payload=None, timeout=3):
            calls.append((path, payload))
            if path == "/api/show": return {"parameters": "temperature 0.6", "model_info": {"qwen3.context_length": 40960}}
            if path == "/api/tags": return {"models": []}
            return {}
        with mock.patch.object(ollama_ctx, "is_ollama", return_value=True), mock.patch.object(ollama_ctx, "_api", side_effect=api), \
             mock.patch.object(ollama_ctx, "target_ctx", return_value=16384), mock.patch.object(core, "confirm", return_value=True):
            msg = ollama_ctx.ensure("qwen3:8b")
        try:
            self.assertIn("qwen3:8b-alf", msg)
            self.assertIn(("/api/create", {"model": "qwen3:8b-alf", "from": "qwen3:8b", "parameters": {"num_ctx": 16384}, "stream": False}), calls)
            self.assertEqual(core.MODEL_ALIAS["qwen3:8b"], "qwen3:8b-alf")
        finally: core.MODEL_ALIAS.pop("qwen3:8b", None)
