"""Remembering earlier requests, voice questions, and not missing the wake word while busy."""
import queue
import threading
import time
import unittest
from unittest import mock


class RecentRequestsTest(unittest.TestCase):
    def setUp(self):
        from alf import tasks
        self.tasks = tasks
        self._saved = dict(tasks.SESSIONS)
        tasks.SESSIONS.clear()

    def tearDown(self):
        self.tasks.SESSIONS.clear(); self.tasks.SESSIONS.update(self._saved)

    def test_a_request_about_earlier_work_sees_what_was_done(self):
        old = self.tasks.new("Open my Proton email on Firefox")
        old.outcome, old.summary = "finished", "Opened Proton Mail in Firefox."
        old.messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": "1", "function": {"name": "open_browser", "arguments": '{"browser": "firefox", "url": "https://mail.proton.me"}'}}]})
        note = self.tasks.recent_note("Start a new email on my email that you opened before")
        self.assertIn("RECENT REQUESTS", note)
        self.assertIn("Proton", note); self.assertIn("open_browser(browser=firefox", note)

    def test_unrelated_requests_stay_isolated(self):
        self.tasks.new("Open my Proton email on Firefox")
        self.assertEqual(self.tasks.recent_note("what time is it in Tokyo"), "")

    def test_persian_reference_to_earlier_work(self):
        self.tasks.new("open gmail")
        self.assertIn("RECENT REQUESTS", self.tasks.recent_note("همون ایمیلی که قبلا باز کردی رو ببند"))


class VoiceQuestionTest(unittest.TestCase):
    def test_ask_user_in_a_voice_task_is_asked_out_loud(self):
        from alf import fs, service
        service._TL.voice = True
        try:
            with mock.patch.dict(service._SERVICE, {"state": "listening", "loop_thread": threading.current_thread(), "cfg": {}}), \
                 mock.patch.object(service, "_say_aloud") as say, mock.patch.object(service, "_log_heard"), \
                 mock.patch.object(service, "_next_heard", return_value={"text": "Proton Mail"}), mock.patch("builtins.print"):
                self.assertEqual(fs.ask_user("Which email service?"), "Proton Mail")
            say.assert_called_with("Which email service?")
        finally:
            service._TL.voice = False

    def test_no_answer_does_not_hang_the_task(self):
        from alf import fs, service
        service._TL.voice = True
        try:
            with mock.patch.dict(service._SERVICE, {"state": "listening", "loop_thread": threading.current_thread(), "cfg": {}}), \
                 mock.patch.object(service, "_say_aloud"), mock.patch.object(service, "_log_heard"), \
                 mock.patch.object(service, "_next_heard", return_value={"text": ""}), mock.patch("builtins.print"):
                self.assertIn("no answer", fs.ask_user("Which one?"))
        finally:
            service._TL.voice = False


class BrowserFollowUpTest(unittest.TestCase):
    def test_default_browser_names(self):
        from alf import browser
        with mock.patch.dict(browser.CFG, {"browser": ""}):
            for n in ("default", "open browser", "any", ""):
                self.assertEqual(browser.resolve_browser(n), "default", n)

    def test_proton_mail_even_when_misheard(self):
        from alf import browser
        for t in ("Open my Proton email on Firefox.", "Open my port on email on Firefox."):
            action, args = browser.parse_command(t)
            self.assertEqual((action, args["browser"]), ("open", "firefox"))
            self.assertEqual(browser.normalize_url(args["url"]), "https://mail.proton.me")

    def test_made_up_recipients_are_dropped(self):
        from alf import browser
        with mock.patch.object(browser, "open_browser", return_value="opened") as ob, mock.patch.object(browser, "mail_service", return_value="gmail"):
            browser.browser_compose_email("firefox", to="recipient@example.com, sam@real.org")
        self.assertIn("sam%40real.org", ob.call_args[0][1]); self.assertNotIn("example.com", ob.call_args[0][1])


class ContinuousHearingTest(unittest.TestCase):
    def test_utterances_queued_while_busy_are_not_lost(self):
        from alf import service
        q = queue.Queue()
        q.put(("a.wav", time.time() - 30, {"secs": 1.0}))     # said before the question: skipped
        q.put(("b.wav", time.time() + 1, {"secs": 1.2}))
        with mock.patch.dict(service._EAR, {"q": q, "on": True}), \
             mock.patch.object(service.media, "transcribe_utterance", side_effect=lambda p, **k: {"text": p}) as tr, \
             mock.patch.object(service.media, "discard_utterance"):
            self.assertEqual(service._next_heard(2, ["en"], since=time.time())["text"], "b.wav")
        self.assertEqual(tr.call_count, 1)

    def test_long_chatter_without_the_name_gets_one_pass(self):
        from alf import media, service
        accept = lambda t: service.extract_wake_command(t, ["alf", "alfi"])[0]
        calls = []
        def fake(p, lang="", prompt=""):
            calls.append(lang); media._LAST_STT.update(language="en", logprob=-0.9)
            return "we were talking about the weather all day long today"
        with mock.patch.object(media, "transcribe_file", side_effect=fake):
            _, _, ok = media._transcribe_best("x.wav", "", "Alf.", ["en", "fa"], accept)
        self.assertFalse(ok); self.assertEqual(len(calls), 1)

    def test_whisper_hint_has_service_names(self):
        from alf import service
        h = service._hint(["alf", "alfi"])
        self.assertTrue(h.startswith("Alf, Alfi.")); self.assertIn("Proton Mail", h)


class TurnTimerTest(unittest.TestCase):
    def test_worked_for_is_per_request(self):
        from alf import cognition
        cognition._TURN.t0 = time.time() - 4975; cognition._TURN.tools = 2
        cognition.ui_turn_start()
        self.assertLess(time.time() - cognition._turn().t0, 2); self.assertEqual(cognition._turn().tools, 0)


if __name__ == "__main__":
    unittest.main()
