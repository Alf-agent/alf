import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class ServiceAndRulesTest(unittest.TestCase):
    def setUp(self):
        self.home, self.ws = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.environ["ALF_HOME"] = str(Path(self.home) / ".alf")
        from alf import cli, connectors, core, media, rules, runner, service, vault
        self.cli, self.connectors, self.core = cli, connectors, core
        self.media, self.rules, self.runner, self.service, self.vault = media, rules, runner, service, vault
        core.set_root(self.ws)
        core.CFG["service_mode"] = False
        core.CFG["yes"] = False
        vault.HOME = Path(os.environ["ALF_HOME"])
        vault.FILE = vault.HOME / "vault.json"
        connectors.HOME = vault.HOME
        connectors.FILE = vault.HOME / "connectors.json"

    def test_wake_word_detection_alf_and_alfi(self):
        self.assertEqual(self.service.extract_wake_command("Alf check my email"), (True, "check my email"))
        self.assertEqual(self.service.extract_wake_command("Hey Alfi, open camera and tell me what you see"), (True, "open camera and tell me what you see"))
        self.assertEqual(self.service.extract_wake_command("OK Alfie"), (True, ""))
        self.assertEqual(self.service.extract_wake_command("What is the weather today?"), (False, ""))
        self.assertEqual(self.service.extract_wake_command("I talked to my colleague about projects"), (False, ""))

    def test_camera_intent_detection(self):
        self.assertTrue(self.service.wants_camera("open camera"))
        self.assertTrue(self.service.wants_camera("open the camera and check what I am holding"))
        self.assertTrue(self.service.is_bare_camera_open("open camera"))
        self.assertFalse(self.service.is_bare_camera_open("open camera and describe my desk"))
        self.assertFalse(self.service.wants_camera("check my github issues"))

    def test_service_yields_when_mic_busy_and_processes_wake_command(self):
        busy_seq = iter([True, False, False])
        heard_seq = iter([
            {"text": "random background chatter", "tone": ""},
            {"text": "Alfi, open camera and check my desk", "tone": "duration=2.1s, energy=moderate energy"},
        ])
        stop_ev = threading.Event()
        spoken = []
        captured_prompts = []

        def fake_listen(**_kw):
            return next(heard_seq)

        def fake_tar(agent, msgs, raw):
            captured_prompts.append((msgs[-1]["content"], raw))
            stop_ev.set()
            return "I see your laptop and you look focused."

        with mock.patch.object(self.media, "ensure_stt_ready"), \
             mock.patch.object(self.media, "is_mic_busy_by_other", side_effect=lambda: next(busy_seq, False)), \
             mock.patch.object(self.media, "listen_with_cues", side_effect=fake_listen), \
             mock.patch.object(self.media, "speak", side_effect=lambda t, **_kw: spoken.append(t)), \
             mock.patch.object(self.media, "wait_speaking"), \
             mock.patch.object(self.service, "_capture_camera_with_notice", return_value="User at desk looking focused."), \
             mock.patch.object(self.service, "preflight", return_value=""), \
             mock.patch.object(self.service.reasoning, "think_act_reflect", side_effect=fake_tar):
            self.service.run_service(stop_event=stop_ev, use_cam=False, foreground=False)

        self.assertEqual(len(captured_prompts), 1)
        self.assertIn("[Live camera observation & user emotion]", captured_prompts[0][0])
        self.assertIn("User at desk looking focused.", captured_prompts[0][0])
        self.assertEqual(captured_prompts[0][1], "open camera and check my desk")
        # silent standby: after the startup intro (off here: speak_replies defaults on but the intro runs only in foreground),
        # Alf says nothing but the answer itself
        self.assertEqual(spoken, ["Got it.", "I see your laptop and you look focused."])

    def test_rules_constraints_block_disallowed_tools_and_ask_permission(self):
        rules_path = self.rules.rules_file("global")
        rules_path.parent.mkdir(parents=True, exist_ok=True)
        rules_path.write_text(json.dumps({
            "constraints": {
                "denied_tools": ["delete_path"],
                "blocked_commands": ["sudo "],
                "require_permission_for": ["camera", "write_file"],
            }
        }))
        ok, reason = self.rules.check_tool_permission("orchestrator", "delete_path", {"path": "a.txt"})
        self.assertFalse(ok)
        self.assertIn("denied", reason)

        ok, reason = self.rules.check_tool_permission("coder", "run_command", {"command": "sudo rm -rf /tmp/x"})
        self.assertFalse(ok)
        self.assertIn("blocked_commands", reason)

        with mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch.object(self.rules, "confirm", return_value=False) as conf:
            ok, reason = self.rules.check_tool_permission("orchestrator", "read_camera", {})
        conf.assert_called_once()
        self.assertFalse(ok)
        self.assertIn("denied by user", reason)

    def test_rules_init_sample_and_platform_sync(self):
        target, created = self.rules.init_rules("global")
        self.assertTrue(created)
        self.assertTrue(target.is_file())
        self.assertTrue(self.rules.sample_file().is_file())

        # Add a real email + figma entry and sync into connectors
        data = json.loads(target.read_text())
        data["platforms"] = {
            "my-mail": {
                "preset": "email",
                "user": "alice@gmail.com",
                "secret": "vault:conn.my-mail",
                "policy": "ask",
            },
            "my-figma": {
                "preset": "figma",
                "secret": "vault:conn.my-figma",
                "policy": "read",
            },
        }
        target.write_text(json.dumps(data))
        with mock.patch.object(self.vault, "keyring", None), \
             mock.patch.object(self.rules, "confirm", return_value=True):
            self.vault.set_secret("conn.my-mail", "app-pw-123456")
            self.vault.set_secret("conn.my-figma", "figd_12345678")
            msg = self.rules.sync_platforms(interactive=True)

        self.assertIn("my-mail", msg)
        self.assertIn("my-figma", msg)
        conns = self.connectors.load()
        self.assertEqual(conns["my-mail"]["imap_host"], "imap.gmail.com")
        self.assertEqual(conns["my-figma"]["base_url"], "https://api.figma.com")

    def test_mic_lock_blocks_concurrent_nonblocking_acquire(self):
        with self.media.mic_lock(blocking=True):
            self.assertTrue(self.media.is_mic_busy_by_other())
            with self.assertRaises(BlockingIOError):
                with self.media.mic_lock(blocking=False):
                    pass


if __name__ == "__main__":
    unittest.main()
