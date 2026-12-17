import array
import io
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class CameraVoiceTest(unittest.TestCase):
    def setUp(self):
        self.home, self.ws = tempfile.mkdtemp(), tempfile.mkdtemp()
        os.environ["ALF_HOME"] = str(Path(self.home) / ".alf")
        from alf import agents, camera, cli, core, media, preflight, reasoning, settings
        self.agents, self.camera, self.cli, self.core = agents, camera, cli, core
        self.media, self.preflight, self.reasoning, self.settings = media, preflight, reasoning, settings
        settings._STATE["pinned"] = None
        core.set_root(self.ws)

    def test_camera_and_voice_tools_registered_on_agents(self):
        for tool_name in ("read_camera", "capture_camera", "inspect_image", "listen_voice", "speak_aloud"):
            self.assertIn(tool_name, self.core.REG)
            self.assertIn(tool_name, self.agents.ORCH.tools)
            self.assertIn(tool_name, self.agents.AGENTS["designer"].tools)

    def test_avfoundation_camera_list_skips_screen_capture_for_default(self):
        sample_stderr = (
            "[AVFoundation indev @ 0x1] AVFoundation video devices:\n"
            "[AVFoundation indev @ 0x1] [0] Capture screen 0\n"
            "[AVFoundation indev @ 0x1] [1] FaceTime HD Camera\n"
            "[AVFoundation indev @ 0x1] AVFoundation audio devices:\n"
            "[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone\n"
        )
        fake = SimpleNamespace(returncode=0, stderr=sample_stderr, stdout="")
        with mock.patch("sys.platform", "darwin"), \
             mock.patch("shutil.which", return_value="/opt/homebrew/bin/ffmpeg"), \
             mock.patch("subprocess.run", return_value=fake):
            cams = self.camera.list_cameras()
            self.assertEqual(cams, [("0", "Capture screen 0"), ("1", "FaceTime HD Camera")])
            self.assertEqual(self.camera.default_camera(), "1")

    def test_capture_ffmpeg_uses_warmup_and_yuvj420p(self):
        out = Path(self.ws) / "cam.jpg"

        def fake_run(cmd, **_kw):
            out.write_bytes(b"\xff\xd8\xff\xe0ok")
            return SimpleNamespace(returncode=0, stderr="")

        with mock.patch("sys.platform", "darwin"), \
             mock.patch("shutil.which", side_effect=lambda b: "/opt/homebrew/bin/ffmpeg" if b == "ffmpeg" else None), \
             mock.patch.object(self.camera, "_is_black_frame", return_value=False), \
             mock.patch("subprocess.run", side_effect=fake_run) as run_mock:
            self.camera.capture_frame(out, device="0")

        cmd = run_mock.call_args[0][0]
        self.assertIn("30", cmd)
        self.assertIn("1280x720", cmd)
        self.assertIn("format=yuvj420p", cmd)
        self.assertIn("-update", cmd)

    def test_black_frame_rejected_with_clear_error(self):
        out = Path(self.ws) / "black.jpg"
        out.write_bytes(b"\xff\xd8\xff\xe0ok")
        with mock.patch("sys.platform", "darwin"), \
             mock.patch("shutil.which", side_effect=lambda b: "/opt/homebrew/bin/ffmpeg" if b == "ffmpeg" else None), \
             mock.patch.object(self.camera, "_capture_ffmpeg", return_value=out), \
             mock.patch.object(self.camera, "_is_black_frame", return_value=True):
            with self.assertRaises(RuntimeError) as ctx:
                self.camera.capture_frame(out, device="0")
        self.assertIn("completely black frame", str(ctx.exception))

    def test_read_camera_captures_and_sends_multimodal_payload(self):
        captured = {}

        def fake_capture(out_path, device=""):
            p = Path(out_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
            return p

        def fake_create(**kw):
            captured.update(kw)
            msg = SimpleNamespace(content="<think>hmm</think>A coffee mug on a desk.")
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

        fake_client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create)))
        with mock.patch.object(self.camera, "capture_frame", side_effect=fake_capture), \
             mock.patch.object(self.camera, "_configured_vision_target", return_value=(fake_client, "qwen3-vl")):
            res = self.camera.read_camera(question="What is on the desk?", save_to="media/desk.jpg")

        self.assertIn("[saved media/desk.jpg]", res)
        self.assertIn("A coffee mug on a desk.", res)
        self.assertTrue((Path(self.ws) / "media" / "desk.jpg").is_file())
        self.assertEqual(captured["model"], "qwen3-vl")
        parts = captured["messages"][0]["content"]
        self.assertEqual(parts[0], {"type": "text", "text": "What is on the desk?"})
        self.assertTrue(parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_vision_and_voice_settings_load(self):
        ws_dir = Path(self.ws) / ".alf"
        ws_dir.mkdir()
        (ws_dir / "settings.json").write_text(json.dumps({
            "voice": "Samantha",
            "speech_rate": 190,
            "camera_device": "1",
            "vision": {"model": "qwen3-vl", "url": "http://localhost:11434/v1"},
            "stt": {"lang": "en"},
        }))
        self.settings.reload_settings()
        self.assertEqual(self.core.CFG["voice"], "Samantha")
        self.assertEqual(self.core.CFG["speech_rate"], 190)
        self.assertEqual(self.core.CFG["camera_device"], "1")
        self.assertEqual(self.core.CFG["vision_model"], "qwen3-vl")
        self.assertEqual(self.core.CFG["stt_lang"], "en")

    def test_clean_for_speech_and_speak(self):
        cleaned = self.media.clean_for_speech("✅ **Done!** Check `app.py` and [docs](https://example.com).\n```python\nprint(1)\n```\nFiles: app.py")
        self.assertEqual(cleaned, "Done! Check app.py and docs.")

        fake_proc = mock.MagicMock()
        fake_proc.poll.return_value = None
        with mock.patch("shutil.which", side_effect=lambda b: "/usr/bin/say" if b == "say" else None), \
             mock.patch("subprocess.Popen", return_value=fake_proc) as popen:
            self.core.CFG["voice"] = "Samantha"
            self.core.CFG["speech_rate"] = 180
            self.media.speak("✅ Hello **world**", wait=True)
        popen.assert_called_once()
        cmd = popen.call_args[0][0]
        self.assertEqual(cmd, ["say", "-v", "Samantha", "-r", "180", "Hello world"])
        fake_proc.wait.assert_called_once()

    def test_listen_vad_stops_on_trailing_silence(self):
        # 3 baseline quiet chunks + 4 loud speech chunks + 6 silent chunks
        quiet = array.array("h", [20] * 1600).tobytes()
        loud = array.array("h", [2500] * 1600).tobytes()
        stream = io.BytesIO(quiet * 3 + loud * 4 + quiet * 6)

        fake_proc = mock.MagicMock()
        fake_proc.stdout = stream
        fake_proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.media, "need"), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.media, "transcribe_file", return_value="hello alf") as tr:
            heard = self.media.listen(seconds=0, silence_sec=0.5, max_seconds=5)
        self.assertEqual(heard, "hello alf")
        tr.assert_called_once()

    def test_listen_vad_skips_transcribe_on_pure_silence(self):
        quiet = array.array("h", [10] * 1600).tobytes()
        fake_proc = mock.MagicMock()
        fake_proc.stdout = io.BytesIO(quiet * 8)
        fake_proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.media, "need"), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.media, "transcribe_file") as tr:
            heard = self.media.listen(seconds=0, silence_sec=0.5, max_seconds=1)
        self.assertEqual(heard, "")
        tr.assert_not_called()

    def test_preflight_camera_does_not_require_image_gen_server(self):
        caps = self.preflight._detect("look at my camera and tell me what photo you see")
        self.assertIn("camera", caps)
        self.assertNotIn("image", caps)

    def test_reasoning_handles_multimodal_content_list(self):
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": [{"type": "text", "text": "what is this?"}, {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAA"}}]},
        ]
        self.assertEqual(self.reasoning._text_of(msgs[1]["content"]), "what is this?")

    def test_ollama_non_vision_model_triggers_guided_setup(self):
        img = Path(self.ws) / "snap.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        resp_msg = SimpleNamespace(content="A keyboard on a desk.")
        vision_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_kw: SimpleNamespace(choices=[SimpleNamespace(message=resp_msg)])))
        )
        with mock.patch.object(self.camera, "_ollama_supports_vision", return_value=False), \
             mock.patch.object(self.camera, "_prompt_vision_setup", return_value=(vision_client, "moondream")) as setup:
            ans = self.camera.analyze_image(img, "What do you see?")
        setup.assert_called_once()
        self.assertEqual(ans, "A keyboard on a desk.")

    def test_voice_loop_speaks_ready_and_confirmation_cues(self):
        spoken = []
        heard_seq = iter(["what time is it", "stop"])

        def fake_speak(text, wait=False, **_kw):
            spoken.append((text, wait))

        with mock.patch.object(self.cli, "has_stt", return_value=True), \
             mock.patch.object(self.cli, "ensure_stt_ready"), \
             mock.patch.object(self.cli, "listen", side_effect=lambda **_kw: next(heard_seq)), \
             mock.patch.object(self.cli, "speak", side_effect=fake_speak), \
             mock.patch.object(self.cli, "wait_speaking"), \
             mock.patch.object(self.cli, "stop_speaking"), \
             mock.patch.object(self.cli, "_run_sync_task", return_value="It is 8 PM."):
            self.cli._voice_loop([{"role": "system", "content": "sys"}])

        self.assertEqual(spoken, [
            ("Hi, I am listening.", True),
            ("Voice received, working on it.", False),
            ("It is 8 PM.", True),
            ("I am listening.", True),
            ("Goodbye.", True),
        ])


    def test_uncached_stt_model_requires_permission(self):
        self.media._APPROVED_STT_MODELS.clear()
        with mock.patch.object(self.media, "_is_stt_cached", return_value=False), \
             mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", return_value="3"):
            with self.assertRaises(RuntimeError) as ctx:
                self.media._ensure_stt_model_permission("mlx-community/whisper-large-v3-turbo", "mlx_whisper")
        self.assertIn("not approved", str(ctx.exception))

    def test_openai_env_key_does_not_silently_upload_audio(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test-123"}, clear=False):
            self.core.CFG["stt_url"] = ""
            self.assertIsNone(self.media._transcribe_remote(Path(self.ws) / "a.wav"))

    def test_remote_vision_requires_confirmation(self):
        self.camera._APPROVED_REMOTE_VISION.clear()
        img = Path(self.ws) / "snap.jpg"
        img.write_bytes(b"\xff\xd8\xff\xe0fake-jpeg")
        remote_client = SimpleNamespace(base_url="https://api.example.com/v1", chat=SimpleNamespace(completions=SimpleNamespace(create=mock.MagicMock())))
        with mock.patch.object(self.camera, "_configured_vision_target", return_value=(remote_client, "gpt-4o")), \
             mock.patch.object(self.camera, "confirm", return_value=False) as conf:
            with self.assertRaises(RuntimeError) as ctx:
                self.camera.analyze_image(img, "What is this?")
        conf.assert_called_once()
        remote_client.chat.completions.create.assert_not_called()
        self.assertIn("not approved", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
