import hashlib
import importlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TtsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.mkdtemp()
        os.environ["ALF_HOME"] = cls.home
        cls.core = importlib.import_module("alf.core")
        cls.tts = importlib.import_module("alf.tts")
        cls.media = importlib.import_module("alf.media")

    def setUp(self):
        self.saved = {k: self.core.CFG.get(k) for k in ("voice", "tts_engine", "speech_rate", "speak_max_chars")}
        self.core.CFG.update({"voice": "", "tts_engine": "auto", "speech_rate": 0, "speak_max_chars": 420})

    def tearDown(self):
        self.core.CFG.update(self.saved)

    def test_for_ear_reads_naturally(self):
        t = self.tts.for_ear("See https://x.com/a and /Users/me/proj/app.py, e.g. 5-10% faster -> done; ok")
        self.assertNotIn("http", t); self.assertNotIn("/Users", t)
        self.assertIn("the link on screen", t); self.assertIn("app.py", t)
        self.assertIn("for example", t); self.assertIn("5 to 10 percent", t); self.assertIn(" to done", t)

    def test_long_reply_becomes_short_spoken_summary(self):
        text = " ".join(f"This is sentence number {i} of the answer." for i in range(40))
        t = self.tts.for_ear(text, max_chars=120)
        self.assertLess(len(t), 220)
        self.assertTrue(t.endswith("The rest is on screen."))
        self.assertEqual(self.tts.for_ear(text, max_chars=0).count("sentence"), 40)

    def test_persian_text_for_ear(self):
        t = self.tts.for_ear("قیمت ۲۰٪ کمتر شد. 5-10 روز طول می‌کشد. https://x.com", max_chars=0)
        self.assertIn("لینک روی صفحه", t); self.assertIn("5 تا 10", t); self.assertNotIn("http", t)
        long = " ".join("این جمله شماره یک از پاسخ است." for _ in range(30))
        self.assertTrue(self.tts.for_ear(long, max_chars=80).endswith("بقیه‌اش روی صفحه است."))

    def test_language_switch_and_note(self):
        lang = importlib.import_module("alf.lang")
        saved = self.core.CFG.get("reply_lang")
        try:
            self.core.CFG["reply_lang"] = "auto"
            self.assertEqual(lang.note("what time is it"), "")
            self.assertIn("Persian", lang.note("ساعت چنده؟"))
            self.assertIn("Persian", lang.note("speak Persian with me"))
            self.assertEqual(self.core.CFG["reply_lang"], "fa")
            self.assertIn("Persian", lang.note("open my notes"))                 # sticks for later requests
            self.assertIn("fa", lang.stt_languages())
            self.assertIn("English", lang.note("انگلیسی جواب بده"))
            self.assertIsNone(lang.requested("write a poem in persian"))         # one-off content, not a switch
        finally:
            self.core.CFG["reply_lang"] = saved

    def test_chunks_start_short_and_keep_all_text(self):
        text = "Sure. " + " ".join(f"Point {i} is about something useful, with a detail." for i in range(12))
        parts = self.tts.chunks(text)
        self.assertLessEqual(len(parts[0]), 90)
        self.assertTrue(all(len(p) <= 260 for p in parts))
        self.assertEqual(" ".join(parts).split(), text.split())

    def test_engine_choice(self):
        with mock.patch("shutil.which", side_effect=lambda b: "/usr/bin/say" if b == "say" else None), \
             mock.patch.object(self.tts, "kokoro_ready", return_value=True):
            self.assertEqual(self.tts.engine_for("hello"), ("kokoro", "af_heart"))
            self.core.CFG["voice"] = "am_michael"
            self.assertEqual(self.tts.engine_for("hello"), ("kokoro", "am_michael"))
            with mock.patch.object(self.tts, "persian_ready", return_value=False):
                self.assertEqual(self.tts.engine_for("سلام دوست من")[0], "say")   # Kokoro has no Persian voice
            with mock.patch.object(self.tts, "persian_ready", return_value=True):
                self.assertEqual(self.tts.engine_for("سلام دوست من"), ("piper", "fa_IR-ganji_adabi-medium"))
            self.core.CFG["voice"] = "Samantha"                                      # explicit macOS voice wins
            self.assertEqual(self.tts.engine_for("hello"), ("say", "Samantha"))
        with mock.patch("shutil.which", side_effect=lambda b: "/usr/bin/say" if b == "say" else None), \
             mock.patch.object(self.tts, "kokoro_ready", return_value=False), \
             mock.patch.object(self.tts, "say_voices", return_value=[("Zarvox", "en_US"), ("Ava (Premium)", "en_US"), ("Samantha", "en_US")]):
            self.core.CFG["voice"] = ""
            self.assertEqual(self.tts.engine_for("hello"), ("say", "Ava (Premium)"))

    def test_tampered_model_download_is_rejected(self):
        d = Path(tempfile.mkdtemp())
        payload = b"x" * 64
        fake = mock.MagicMock()
        fake.__enter__.return_value = fake
        fake.geturl.return_value = "https://objects.githubusercontent.com/f"
        fake.read.side_effect = [payload, b""]
        files = {"voices-v1.0.bin": ("0" * 64, len(payload))}
        with mock.patch("urllib.request.urlopen", return_value=fake):
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                self.tts._download_verified("https://x/voices-v1.0.bin", d / "voices-v1.0.bin", *files["voices-v1.0.bin"])
        self.assertEqual(list(d.iterdir()), [])                                    # nothing kept, not even the .part file
        fake.read.side_effect = [payload, b""]
        files = {"voices-v1.0.bin": (hashlib.sha256(payload).hexdigest(), len(payload))}
        with mock.patch("urllib.request.urlopen", return_value=fake):
            self.tts._download_verified("https://x/voices-v1.0.bin", d / "voices-v1.0.bin", *files["voices-v1.0.bin"])
        self.assertEqual((d / "voices-v1.0.bin").read_bytes(), payload)

    def test_playback_plays_in_order_and_stops(self):
        played = []
        procs = []

        def fake_popen(cmd, **_kw):
            p = mock.MagicMock(); p.poll.return_value = 0; played.append(Path(cmd[-1]).name); procs.append(p); return p
        render = lambda piece, path: (path.write_bytes(b"RIFF"), path)[1]
        with mock.patch("subprocess.Popen", side_effect=fake_popen), mock.patch.object(self.tts, "player_cmd", side_effect=lambda w: ["afplay", str(w)]):
            pb = self.tts.Playback(["one.", "two.", "three."], render)
            pb.wait(5)
        self.assertEqual(played, ["0.wav", "1.wav", "2.wav"])
        self.assertEqual(pb.poll(), 0)
        pb2 = self.tts.Playback(["a."], lambda piece, path: (_ for _ in ()).throw(RuntimeError("boom")))
        self.assertEqual(pb2.wait(5), 0)                                            # a synthesis error ends quietly

    def test_media_speak_uses_engine_and_can_be_stopped(self):
        handle = mock.MagicMock(); handle.poll.return_value = None
        with mock.patch.object(self.tts, "start", return_value=handle) as start:
            self.media.speak("✅ **Done!** see https://example.com", wait=False)
            self.assertEqual(start.call_args[0][0], "Done! see the link on screen")
            self.assertTrue(self.media.is_speaking())
            self.media.stop_speaking()
            handle.terminate.assert_called_once()


if __name__ == "__main__":
    unittest.main()


class ReplyLanguageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = importlib.import_module("alf.core")
        cls.lang = importlib.import_module("alf.lang")

    def setUp(self):
        self.saved = self.core.CFG.get("reply_lang"); self.core.CFG["reply_lang"] = "auto"

    def tearDown(self):
        self.core.CFG["reply_lang"] = self.saved

    def test_target_follows_request_language(self):
        self.assertEqual(self.lang.target("ای میل من چیه؟"), "fa")
        self.assertEqual(self.lang.target("what is my email?"), "en")
        self.assertEqual(self.lang.target("فایل app.py رو باز کن"), "fa")          # code names don't flip it
        self.assertIn("Persian", self.lang.system_note("ای میل من چیه؟"))

    def test_leaked_reasoning_is_dropped(self):
        out = self.lang.clean_answer("The user needs to check settings. No function call.\n\nAnswer: Please check your account settings.")
        self.assertEqual(out, "Please check your account settings.")
        self.assertEqual(self.lang.clean_answer("Answer: keep me"), "Answer: keep me")

    def test_english_reply_to_persian_request_is_translated(self):
        with mock.patch.object(self.lang, "_translate", return_value="لطفاً تنظیمات حساب کاربری خود را بررسی کنید.") as tr:
            out = self.lang.finalize("The user asks.\n\nAnswer: Please check your account settings.", "ای میل من چیه؟")
        tr.assert_called_once_with("Please check your account settings.", "fa")
        self.assertEqual(out, "لطفاً تنظیمات حساب کاربری خود را بررسی کنید.")
        with mock.patch.object(self.lang, "_translate") as tr:
            self.assertEqual(self.lang.finalize("سلام! چطور کمک کنم؟", "سلام"), "سلام! چطور کمک کنم؟")
            self.assertEqual(self.lang.finalize("Done. See `app.py`.", "open app.py"), "Done. See `app.py`.")
        tr.assert_not_called()

    def test_instant_browser_replies_in_persian_without_model(self):
        self.assertEqual(self.lang.quick_fa("✅ Opened Google Chrome"), "✅ Google Chrome را باز کردم.")
        self.assertIn("برای bob@x.com", self.lang.quick_fa("✅ Opened Google Chrome with a new Gmail email to bob@x.com. Review it and press Send."))
        self.assertIsNone(self.lang.quick_fa("⛔ Firefox is not installed"))

    def test_failed_translation_keeps_the_reply(self):
        with mock.patch.object(self.lang, "_translate", side_effect=RuntimeError("model down")):
            self.assertEqual(self.lang.finalize("Opened Chrome.", "کروم رو باز کن"), "Opened Chrome.")


class SystemControlTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = importlib.import_module("alf.core")
        cls.system = importlib.import_module("alf.system")

    def test_model_initiated_actions_ask_first_and_respect_no(self):
        with mock.patch("sys.platform", "darwin"), mock.patch.object(self.system, "_osa", return_value=(True, "40")) as osa, \
             mock.patch.object(self.system.core, "confirm", return_value=False) as ask:
            self.assertEqual(self.system.set_volume("up"), "denied by user")
            self.assertEqual(self.system.system_action("lock_screen"), "denied by user")
        self.assertEqual(ask.call_count, 2)
        self.assertFalse(any("set volume" in str(c) for c in osa.call_args_list))       # nothing changed

    def test_direct_harmless_command_runs_without_question_but_risky_still_asks(self):
        with mock.patch("sys.platform", "darwin"), mock.patch.object(self.system, "_osa", return_value=(True, "40")), \
             mock.patch.object(self.system, "app_installed", return_value=True), \
             mock.patch.object(self.system.core, "confirm", return_value=True) as ask:
            self.assertEqual(self.system.try_quick("volume up"), "✅ Volume set to 55%")
            ask.assert_not_called()
            self.assertEqual(self.system.try_quick("quit spotify"), "✅ Quit spotify")
            ask.assert_called_once()

    def test_blocked_by_macos_privacy_is_explained(self):
        fake = mock.MagicMock(returncode=1, stderr="execution error: Not authorized to send Apple events to System Events. (-1743)", stdout="")
        with mock.patch("subprocess.run", return_value=fake):
            ok, msg = self.system._osa("x")
        self.assertFalse(ok); self.assertIn("Privacy & Security → Automation", msg)
