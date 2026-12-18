import email
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class ConnectorsTest(unittest.TestCase):
    def setUp(self):
        self.home, self.ws = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.environ["ALF_HOME"] = str(Path(self.home) / ".alf")
        from alf import agents, cli, connectors, core, email_conn, vault
        self.agents, self.cli, self.connectors, self.core = agents, cli, connectors, core
        self.email_conn, self.vault = email_conn, vault
        core.set_root(self.ws)
        vault.HOME = Path(os.environ["ALF_HOME"])
        vault.FILE = vault.HOME / "vault.json"
        vault._transient.clear()
        connectors.HOME = vault.HOME
        connectors.FILE = vault.HOME / "connectors.json"
        connectors.AUDIT = vault.HOME / "audit.log"

    def test_connectors_and_email_tools_loaded_by_cli(self):
        for t in ("connector_list", "connector_call", "email_list", "email_read", "email_send", "setup_connection"):
            self.assertIn(t, self.core.REG)
            self.assertIn(t, self.agents.ORCH.tools)
        self.assertIn("/connect", self.core.COMMANDS)
        self.assertIn("/vault", self.core.COMMANDS)

    def test_figma_preset_and_secret_redaction(self):
        with mock.patch.object(self.vault, "secret_prompt", return_value="figd_secret_token_999"), \
             mock.patch.object(self.vault, "keyring", None):
            ok = self.connectors._add("figma", ["--preset", "figma"])
        self.assertTrue(ok)
        self.assertIn("orchestrator", self.connectors.load()["figma"]["grant"])

        captured = {}

        class FakeResp:
            status = 200
            headers = {"Content-Type": "application/json"}

            def read(self, _n=-1):
                return b'{"name":"Mobile App","echo":"figd_secret_token_999"}'

            def __enter__(self): return self
            def __exit__(self, *_a): pass

        class FakeOpener:
            def open(self, req, timeout=30):
                captured["url"] = req.full_url
                captured["headers"] = dict(req.header_items())
                return FakeResp()

        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("1.1.1.1", 0))]), \
             mock.patch("urllib.request.build_opener", return_value=FakeOpener()), \
             mock.patch.object(self.vault, "keyring", None):
            out = self.connectors._call(self.connectors._CallRequest("figma", "GET", "/v1/files/abc123", None, None, "orchestrator"))

        self.assertEqual(captured["url"], "https://api.figma.com/v1/files/abc123")
        self.assertEqual(captured["headers"]["X-figma-token"], "figd_secret_token_999")
        self.assertIn("Mobile App", out)
        self.assertNotIn("figd_secret_token_999", out)

    def test_email_preset_imap_list_read_and_smtp_send(self):
        with mock.patch("sys.stdin.isatty", return_value=False), \
             mock.patch.object(self.vault, "secret_prompt", return_value="app-pass-xyz"), \
             mock.patch.object(self.vault, "keyring", None):
            ok = self.connectors._add("workmail", ["--preset", "email", "--user", "me@gmail.com", "--policy", "ask"])
        self.assertTrue(ok)
        conn = self.connectors.load()["workmail"]
        self.assertEqual(conn["imap_host"], "imap.gmail.com")
        self.assertEqual(conn["smtp_host"], "smtp.gmail.com")

        raw_email = (
            b"From: Alice <alice@example.com>\r\n"
            b"To: me@gmail.com\r\n"
            b"Date: Thu, 17 Dec 2026 10:00:00 +0000\r\n"
            b"Subject: Design Review\r\n\r\n"
            b"Please check the Figma link. Secret leak: app-pass-xyz\r\n"
        )

        class FakeIMAP:
            def login(self, u, p): assert u == "me@gmail.com" and p == "app-pass-xyz"
            def select(self, *_a, **_kw): return ("OK", [b"1"])
            def uid(self, op, arg1, arg2=None):
                if op == "search": return ("OK", [b"42"])
                if op == "fetch": return ("OK", [(b"42 (RFC822)", raw_email)])
                return ("NO", [])
            def logout(self): pass

        with mock.patch("imaplib.IMAP4_SSL", return_value=FakeIMAP()), \
             mock.patch.object(self.vault, "keyring", None):
            listing = self.email_conn.email_list("workmail")
            msg = self.email_conn.email_read("workmail", "42")

        self.assertIn("uid=42", listing)
        self.assertIn("Design Review", listing)
        self.assertIn("Please check the Figma link.", msg)
        self.assertNotIn("app-pass-xyz", msg)

        sent = {}

        class FakeSMTP:
            def __init__(self, *_a, **_kw): pass
            def login(self, u, p): sent["login"] = (u, p)
            def send_message(self, m): sent["to"], sent["subj"] = m["To"], m["Subject"]
            def __enter__(self): return self
            def __exit__(self, *_a): pass

        with mock.patch.object(self.email_conn, "confirm", return_value=True), \
             mock.patch("smtplib.SMTP_SSL", FakeSMTP), \
             mock.patch.object(self.vault, "keyring", None):
            res = self.email_conn.email_send("workmail", "bob@example.com", "Re: Design", "Looks good!")

        self.assertIn("sent email via workmail", res)
        self.assertEqual(sent["to"], "bob@example.com")
        self.assertEqual(sent["subj"], "Re: Design")

    def test_setup_connection_prompts_user_securely(self):
        with mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch.object(self.connectors, "confirm", return_value=True), \
             mock.patch.object(self.vault, "secret_prompt", return_value="ghp_token_12345"), \
             mock.patch.object(self.vault, "keyring", None):
            res = self.connectors.setup_connection("gh", preset="github")
        self.assertIn("connected 'gh'", res)
        self.assertEqual(self.connectors.load()["gh"]["base_url"], "https://api.github.com")

    def test_migrate_to_keyring_moves_plaintext_values_out_of_vault_json(self):
        self.vault.HOME.mkdir(parents=True, exist_ok=True)
        self.vault.FILE.write_text(json.dumps({"names": ["conn.mail"], "values": {"conn.mail": "secret-pw"}}))
        stored = {}

        class FakeKeyring:
            def get_keyring(self): return SimpleNamespace()
            def set_password(self, svc, name, val): stored[(svc, name)] = val
            def get_password(self, svc, name): return stored.get((svc, name))

        with mock.patch.object(self.vault, "keyring", FakeKeyring()):
            moved = self.vault.migrate_to_keyring()
            self.assertEqual(moved, 1)
            self.assertEqual(self.vault.get_secret("conn.mail"), "secret-pw")
        data = json.loads(self.vault.FILE.read_text())
        self.assertNotIn("values", data)
        self.assertEqual(data["names"], ["conn.mail"])

    def test_proton_and_web_portal_email_validation(self):
        self.assertEqual(self.email_conn.infer_mail_servers("user@proton.me"), ("127.0.0.1", 1143, "127.0.0.1", 1025))
        self.assertEqual(self.email_conn.parse_host_port("https://mail.proton.me", 993), ("mail.proton.me", 993))
        with mock.patch("sys.stdin.isatty", return_value=False):
            ok = self.connectors._add("bad", ["--preset", "email", "--user", "user@proton.me", "--imap", "account.proton.me", "--smtp", "account.proton.me"])
        self.assertFalse(ok)

    def test_proton_fallback_when_bridge_not_running(self):
        with mock.patch("sys.stdin.isatty", return_value=False), \
             mock.patch.object(self.vault, "secret_prompt", return_value=""), \
             mock.patch.object(self.vault, "keyring", None):
            ok = self.connectors._add("proton", ["--preset", "email", "--user", "user@proton.me", "--policy", "ask"])
        self.assertTrue(ok)

        # Fallback 1: switch to another configured email account when user picks option 1
        with mock.patch("sys.stdin.isatty", return_value=False), \
             mock.patch.object(self.vault, "secret_prompt", return_value="gmail-pw"), \
             mock.patch.object(self.vault, "keyring", None):
            self.assertTrue(self.connectors._add("gmail-smtp", ["--preset", "email", "--user", "me@gmail.com", "--policy", "ask"]))

        sent = {}

        class FakeSMTP:
            def __init__(self, *_a, **_kw): pass
            def login(self, u, p): sent["login"] = (u, p)
            def send_message(self, m): sent["to"] = m["To"]
            def __enter__(self): return self
            def __exit__(self, *_a): pass

        with mock.patch.object(self.email_conn, "confirm", return_value=True), \
             mock.patch.object(self.email_conn, "_bridge_listening", side_effect=lambda h, p: h != "127.0.0.1"), \
             mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", return_value="1"), \
             mock.patch("smtplib.SMTP_SSL", FakeSMTP), \
             mock.patch.object(self.vault, "keyring", None):
            res = self.email_conn.email_send("proton", "bob@example.com", "Hi", "Hello")
        self.assertIn("sent email via gmail-smtp", res)
        self.assertEqual(sent["to"], "bob@example.com")

        # Fallback 2: open Proton Mail in browser + copy draft to clipboard
        with mock.patch.object(self.email_conn, "confirm", return_value=True), \
             mock.patch.object(self.email_conn, "_bridge_listening", return_value=False), \
             mock.patch.object(self.email_conn, "_other_email_connections", return_value=[]), \
             mock.patch.object(self.email_conn, "_copy_to_clipboard", return_value=True) as clip, \
             mock.patch("webbrowser.open") as wb, \
             mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", return_value="1"), \
             mock.patch.object(self.vault, "keyring", None):
            res = self.email_conn.email_send("proton", "bob@example.com", "Meeting", "Tomorrow 10am")
        clip.assert_called_once()
        wb.assert_called_once_with("https://mail.proton.me/u/0/inbox")
        self.assertIn("opened https://mail.proton.me/u/0/inbox", res)


if __name__ == "__main__":
    unittest.main()
