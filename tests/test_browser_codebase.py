import tempfile, unittest
from pathlib import Path
from unittest import mock


class BrowserTest(unittest.TestCase):
    def setUp(self):
        from alf import cli, browser, tasks, reasoning  # noqa: F401
        self.b, self.tasks, self.reasoning = browser, tasks, reasoning

    def test_parse_plain_commands(self):
        p = self.b.parse_command
        self.assertEqual(p("open chrome"), ("open", {"browser": "chrome", "url": ""}))
        self.assertEqual(p("Open Firefox."), ("open", {"browser": "firefox", "url": ""}))
        self.assertEqual(p("open firefox and go to github.com"), ("open", {"browser": "firefox", "url": "github.com"}))
        self.assertEqual(p("open gmail in chrome"), ("open", {"browser": "chrome", "url": "gmail"}))
        self.assertEqual(p("open chrome and start sending mail"), ("compose", {"browser": "chrome", "to": "", "subject": ""}))
        self.assertEqual(p("open chrome and start sending mail to bob@x.com about lunch"),
                         ("compose", {"browser": "chrome", "to": "bob@x.com", "subject": "lunch"}))
        self.assertEqual(p("close chrome"), ("close", {"browser": "chrome"}))
        self.assertEqual(p("کروم رو باز کن"), ("open", {"browser": "chrome", "url": ""}))
        for t in ("open the camera", "start the server", "open chrome and send an email to my boss saying I'm sick"):
            self.assertIsNone(p(t), t)            # not plain browser commands: they go to the model

    def test_urls_and_compose_links(self):
        self.assertEqual(self.b.normalize_url("github.com"), "https://github.com")
        self.assertEqual(self.b.normalize_url("youtube"), "https://www.youtube.com")
        self.assertTrue(self.b.normalize_url("python asyncio").startswith("https://www.google.com/search?q=python+asyncio"))
        with self.assertRaises(ValueError): self.b.normalize_url("javascript:alert(1)")
        self.assertEqual(self.b.compose_url("gmail", "bob@x.com", "hi there"), "https://mail.google.com/mail/?view=cm&fs=1&to=bob%40x.com&su=hi%20there")
        self.assertIn("outlook.live.com", self.b.compose_url("outlook"))

    def test_quick_path_opens_browser_without_model(self):
        with mock.patch.object(self.b, "launch", return_value="Google Chrome") as launch, \
             mock.patch.object(self.b, "mail_service", return_value="gmail"), \
             mock.patch.object(self.reasoning, "think_act_reflect") as tar:
            self.assertEqual(self.tasks.run("open chrome", "open chrome"), "✅ Opened Google Chrome")
            reply = self.tasks.run("open chrome and start sending mail", "open chrome and start sending mail")
        self.assertIn("gmail email", reply)
        self.assertTrue(launch.call_args_list[1][0][1].startswith("https://mail.google.com/mail/?view=cm"))
        tar.assert_not_called()

    def test_unsafe_link_goes_to_model_and_missing_browser_is_reported(self):
        self.assertIsNone(self.b.try_quick("open chrome and go to javascript:alert(1)"))
        with mock.patch.object(self.b, "launch", side_effect=RuntimeError("Opera is not installed")), \
             mock.patch.object(self.b, "installed_browsers", return_value=["chrome"]):
            self.assertIn("Installed browsers: chrome", self.b.try_quick("open opera"))

    def test_voice_service_uses_the_quick_path(self):
        from alf import service
        with mock.patch.object(service.media, "speak"), mock.patch.object(service.media, "wait_speaking"), \
             mock.patch.object(service, "preflight", return_value=""), \
             mock.patch.object(self.b, "launch", return_value="Firefox") as launch, \
             mock.patch.object(service.reasoning, "think_act_reflect") as tar:
            self.assertEqual(service._handle_wake_utterance("open firefox", "", False, {"speak_replies": False}), "listening")
        launch.assert_called_once_with("firefox", "")
        tar.assert_not_called()


class CodebaseTest(unittest.TestCase):
    def setUp(self):
        from alf import cli, codebase, core  # noqa: F401
        self.c, self.core = codebase, core
        self.tmp = tempfile.TemporaryDirectory(); r = Path(self.tmp.name)
        (r / "app").mkdir(); (r / "web").mkdir()
        (r / "app" / "__init__.py").write_text("")
        (r / "app" / "db.py").write_text('"""Database access."""\nclass Store:\n    def save(self, x): pass\n    def load(self, k): pass\n')
        (r / "app" / "api.py").write_text('"""HTTP API handlers."""\nfrom .db import Store\nfrom . import db\ndef create_user(name):\n    return Store().save(name)\n')
        (r / "main.py").write_text('from app.api import create_user\nif __name__ == "__main__":\n    create_user("x")\n')
        (r / "web" / "util.ts").write_text("export function fmt(x: string) { return x }\n")
        (r / "web" / "index.ts").write_text("import { fmt } from './util'\nexport class App {}\n")
        self.old = self.core.ROOT; self.core.set_root(r)

    def tearDown(self):
        self.core.set_root(self.old); self.tmp.cleanup()

    def test_scan_builds_dependency_map(self):
        m = self.c.scan()
        f = {x["path"]: x for x in m["files"]}
        self.assertEqual(f["app/api.py"]["deps"], ["app/db.py"])
        self.assertEqual(f["main.py"]["deps"], ["app/api.py"])
        self.assertEqual(f["web/index.ts"]["deps"], ["web/util.ts"])
        self.assertIn("class Store(save, load)", f["app/db.py"]["symbols"])
        self.assertIn("runnable: main.py", m["entries"])
        text = self.c.code_map(".")
        self.assertIn("app/db.py (", text); self.assertIn("Database access.", text)

    def test_explain_uses_current_model_with_relevant_files(self):
        seen = {}
        def fake(system, user): seen["user"] = user; return "create_user in app/api.py saves through Store."
        with mock.patch.object(self.c, "ask_model", side_effect=fake):
            out = self.c.explain_code("how is a user created and saved?", ".", "quick")
        self.assertIn("app/api.py", out.split("Files consulted:")[1])
        self.assertIn("def create_user", seen["user"])
        self.assertIn("QUESTION: how is a user created", seen["user"])

    def test_model_info_follows_the_assigned_model(self):
        from alf import models
        prov = mock.Mock(model="local-coder", client="C"); prov.name = "coder"
        with mock.patch.object(models, "current_agent", return_value=mock.Mock(llm=prov)):
            self.assertEqual(self.c.model_info()[:2], ("C", "local-coder"))
        with mock.patch.object(models, "current_agent", return_value=None):
            self.assertEqual(self.c.model_info()[1], self.c.CFG["model"])


if __name__ == "__main__":
    unittest.main()


class SpokenSiteNameTest(unittest.TestCase):
    def test_site_names_split_by_speech_still_resolve(self):
        from alf import browser
        self.assertEqual(browser.normalize_url("Linked In"), "https://www.linkedin.com")
        self.assertEqual(browser.normalize_url("You Tube."), "https://www.youtube.com")
        self.assertEqual(browser.normalize_url("best pizza"), "https://www.google.com/search?q=best+pizza")

    def test_spoken_safari_linkedin_command_with_name(self):
        from alf import service, browser
        ok, cmd = service.extract_wake_command("Alf, Open LinkedIn in Safari.", ["alf", "alfi"])
        self.assertTrue(ok)
        self.assertEqual(browser.parse_command(cmd), ("open", {"browser": "safari", "url": "LinkedIn"}))
        self.assertEqual(service.extract_wake_command("Open LinkedIn in Safari.", ["alf", "alfi"]), (False, ""))
