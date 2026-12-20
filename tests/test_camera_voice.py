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
            self.assertIn(tool_name, self.agents.AGENTS["designer"].tools)
        for cam_tool in ("read_camera", "capture_camera", "inspect_image"):
            self.assertIn(cam_tool, self.agents.ORCH.tools)
        # ORCH should not invoke listen_voice / speak_aloud recursively on normal turns
        self.assertNotIn("listen_voice", self.agents.ORCH.tools)
        self.assertNotIn("speak_aloud", self.agents.ORCH.tools)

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
        self.assertEqual(parts[0]["type"], "text")
        self.assertIn("apparent emotion/mood", parts[0]["text"])
        self.assertIn("What is on the desk?", parts[0]["text"])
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
        # 6 baseline quiet chunks + 4 speech chunks (quiet MacBook mic ~150 RMS) + 7 silent chunks
        quiet = array.array("h", [20] * 1600).tobytes()
        speech = array.array("h", [180 if i % 10 < 5 else -180 for i in range(1600)]).tobytes()
        stream = io.BytesIO(quiet * 6 + speech * 4 + quiet * 7)

        fake_proc = mock.MagicMock()
        fake_proc.stdout = stream
        fake_proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.media, "need"), \
             mock.patch.object(self.media, "default_mic", return_value=":0"), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.media, "transcribe_file", return_value="hello alf") as tr:
            heard = self.media.listen(seconds=0, silence_sec=0.6, max_seconds=5, auto_stop=True)
        self.assertEqual(heard, "hello alf")
        tr.assert_called_once()

    def test_manual_enter_controls_recording_end(self):
        speech = array.array("h", [500 if i % 10 < 5 else -500 for i in range(1600)]).tobytes()
        stream = io.BytesIO(speech * 5)
        fake_proc = mock.MagicMock()
        fake_proc.stdout = stream
        fake_proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.media, "need"), \
             mock.patch.object(self.media, "default_mic", return_value=":0"), \
             mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", return_value="") as inp, \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.media, "transcribe_file", return_value="user stopped when ready"):
            heard = self.media.listen(seconds=0)
        inp.assert_called_once()
        self.assertEqual(heard, "user stopped when ready")

    def test_runner_preserves_answer_over_boilerplate_finish_summary(self):
        from alf import runner
        for msg in (
            "DONE: Before replying, verify the deliverables and call finish(status, summary, files).",
            "DONE: Verified no pending deliverables. How can I assist you further?",
        ):
            out = runner._finished_output(
                msg,
                False,
                "",
                last_answer="You can run git log -- README.md to check.",
            )
            self.assertEqual(out, "✅ You can run git log -- README.md to check.")

    def test_runner_returns_direct_qa_reply_without_nudging_finish(self):
        from alf import runner
        agent = SimpleNamespace(name="orchestrator", tools=[], must_finish=True)
        fake_msg = SimpleNamespace(content="Yes, I can hear you and see you clearly!", tool_calls=None)
        fake_msg.model_dump = lambda **_kw: {"role": "assistant", "content": fake_msg.content}
        fake_resp = SimpleNamespace(choices=[SimpleNamespace(message=fake_msg)])
        with mock.patch.object(runner.client.chat.completions, "create", return_value=fake_resp) as create_mock:
            out = runner.loop(agent, [{"role": "system", "content": "sys"}, {"role": "user", "content": "can you hear me?"}])
        create_mock.assert_called_once()
        self.assertEqual(out, "Yes, I can hear you and see you clearly!")

    def test_voice_loop_recovers_from_transient_mic_error(self):
        spoken = []
        calls = {"n": 0}

        def fake_listen(**_kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("transient mic glitch")
            return {"text": "stop", "tone": ""}

        with mock.patch.object(self.cli, "has_stt", return_value=True), \
             mock.patch.object(self.cli, "ensure_stt_ready"), \
             mock.patch.object(self.cli, "listen_with_cues", side_effect=fake_listen), \
             mock.patch.object(self.cli, "speak", side_effect=lambda t, **_kw: spoken.append(t)), \
             mock.patch.object(self.cli, "stop_speaking"), \
             mock.patch("sys.stdin.isatty", return_value=True), \
             mock.patch("builtins.input", return_value=""):
            self.cli._voice_loop([{"role": "system", "content": "sys"}])

        self.assertEqual(calls["n"], 2)
        self.assertIn("Goodbye.", spoken)

    def test_manual_enter_closes_pipes_after_reader_join(self):
        # Verify real subprocess Popen pipe cleanup never raises PyMemoryView_FromBuffer on Ctrl+C / Enter
        import sys as _sys
        cmd = [_sys.executable, "-c", "import sys, time\nfor _ in range(100):\n sys.stdout.buffer.write(b'\\x10\\x00'*1600)\n sys.stdout.buffer.flush()\n time.sleep(0.05)"]
        proc = __import__("subprocess").Popen(cmd, stdout=__import__("subprocess").PIPE, stderr=__import__("subprocess").PIPE)
        chunks = []
        ready = __import__("threading").Event()
        stop_ev = __import__("threading").Event()

        def _r():
            try:
                while not stop_ev.is_set():
                    d = proc.stdout.read(3200)
                    if not d: break
                    chunks.append(d); ready.set()
            except (ValueError, OSError): pass
            finally: ready.set()

        t = __import__("threading").Thread(target=_r, daemon=True)
        t.start()
        ready.wait(timeout=3.0)
        stop_ev.set()
        err = self.media._stop_proc_and_join(proc, t)
        self.assertEqual(err, "")
        self.assertGreater(len(chunks), 0)

    def test_quiet_speech_normalized_and_silence_hallucination_rejected(self):
        import wave
        wav_path = Path(self.ws) / "quiet.wav"
        # Quiet speech (~180 amplitude, peak 320) -> should be accepted & normalized before STT
        quiet_speech = array.array("h", [280 if i % 20 < 10 else -280 for i in range(16000)]).tobytes()
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(quiet_speech)
        ok, stats = self.media._prepare_audio_for_stt(wav_path)
        self.assertTrue(ok)
        self.assertGreaterEqual(stats["active_pct"], 80)
        with wave.open(str(wav_path), "rb") as wf:
            norm_samples = array.array("h"); norm_samples.frombytes(wf.readframes(wf.getnframes()))
        self.assertGreater(max(abs(x) for x in norm_samples), 5000)

        # Single click + room noise that Whisper hallucinates as "You" -> should be rejected
        click_noise = ([25] * 15800) + ([400] * 200)
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(array.array("h", click_noise).tobytes())
        with mock.patch.object(self.media, "need"), \
             mock.patch.object(self.media, "default_mic", return_value=":0"), \
             mock.patch.object(self.media, "_record_until_enter", side_effect=lambda out, *_a, **_kw: Path(out).write_bytes(wav_path.read_bytes()) or True), \
             mock.patch.object(self.media, "transcribe_file", return_value="You"):
            res = self.media.listen_with_cues(seconds=0)
        self.assertEqual((res["text"], res["tone"]), ("", ""))

    def test_default_mic_skips_virtual_loopback(self):
        sample_stderr = (
            "[AVFoundation indev @ 0x1] AVFoundation audio devices:\n"
            "[AVFoundation indev @ 0x1] [0] Microsoft Teams Audio\n"
            "[AVFoundation indev @ 0x1] [1] MacBook Pro Microphone\n"
        )
        fake = SimpleNamespace(returncode=0, stderr=sample_stderr, stdout="")
        self.core.CFG["mic_device"] = ""
        with mock.patch("sys.platform", "darwin"), \
             mock.patch("shutil.which", return_value="/opt/homebrew/bin/ffmpeg"), \
             mock.patch("subprocess.run", return_value=fake):
            self.assertEqual(self.media.default_mic(), ":1")

    def test_listen_vad_skips_transcribe_on_pure_silence(self):
        quiet = array.array("h", [10] * 1600).tobytes()
        fake_proc = mock.MagicMock()
        fake_proc.stdout = io.BytesIO(quiet * 8)
        fake_proc.communicate.return_value = (b"", b"")
        with mock.patch.object(self.media, "need"), \
             mock.patch.object(self.media, "default_mic", return_value=":0"), \
             mock.patch("subprocess.Popen", return_value=fake_proc), \
             mock.patch.object(self.media, "transcribe_file") as tr:
            heard = self.media.listen(seconds=0, silence_sec=0.5, max_seconds=1, auto_stop=True)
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
        heard_seq = iter([
            {"text": "what time is it", "tone": "duration=1.8s, energy=moderate energy, delivery=natural, active_speech=80%"},
            {"text": "stop", "tone": ""},
        ])
        sent_tasks = []

        def fake_speak(text, wait=False, **_kw):
            spoken.append((text, wait))

        def fake_run(task, _msgs, raw_prompt=None):
            sent_tasks.append((task, raw_prompt))
            return "It is 8 PM."

        with mock.patch.object(self.cli, "has_stt", return_value=True), \
             mock.patch.object(self.cli, "ensure_stt_ready"), \
             mock.patch.object(self.cli, "listen_with_cues", side_effect=lambda **kw: (kw.get("on_recorded") and kw["on_recorded"](), next(heard_seq))[1]), \
             mock.patch.object(self.cli, "speak", side_effect=fake_speak), \
             mock.patch.object(self.cli, "wait_speaking"), \
             mock.patch.object(self.cli, "stop_speaking"), \
             mock.patch.object(self.cli, "_run_sync_task", side_effect=fake_run):
            self.cli._voice_loop([{"role": "system", "content": "sys"}])

        self.assertEqual(spoken, [
            ("Hi, I started listening.", True),
            ("Finished listening.", True),
            ("Voice received, working on your request.", False),
            ("It is 8 PM.", True),
            ("Your request has been responded to.", True),
            ("I started listening.", True),
            ("Finished listening.", True),
            ("Goodbye.", True),
        ])
        self.assertIn("[Voice tone & emotion cues]", sent_tasks[0][0])
        self.assertIn("User prompt: what time is it", sent_tasks[0][0])
        self.assertEqual(sent_tasks[0][1], "what time is it")

    def test_voice_once_runs_single_turn_and_listen_command_removed(self):
        from alf import cognition
        self.assertFalse(hasattr(self.cli, "_listen_command"))
        self.assertNotIn("/listen", cognition._SLASH_COMMANDS)
        spoken = []

        def fake_listen(**kw):
            if kw.get("on_recorded"):
                kw["on_recorded"]()
            return {"text": "hello", "tone": "duration=2.0s"}

        with mock.patch.object(self.cli, "has_stt", return_value=True), \
             mock.patch.object(self.cli, "ensure_stt_ready"), \
             mock.patch.object(self.cli, "listen_with_cues", side_effect=fake_listen), \
             mock.patch.object(self.cli, "speak", side_effect=lambda t, wait=False, **_kw: spoken.append((t, wait))), \
             mock.patch.object(self.cli, "wait_speaking"), \
             mock.patch.object(self.cli, "stop_speaking"), \
             mock.patch.object(self.cli, "_run_sync_task", return_value="Hi there!"):
            self.cli._voice_command("/voice --once", [{"role": "system", "content": "sys"}])

        self.assertEqual(spoken, [
            ("Hi, I started listening.", True),
            ("Finished listening.", True),
            ("Voice received, working on your request.", False),
            ("Hi there!", True),
            ("Your request has been responded to.", True),
        ])

    def test_voice_cam_and_camera_command_include_emotion_and_confirmations(self):
        spoken = []
        sent_tasks = []
        out_buf = io.StringIO()

        def fake_speak(text, wait=False, **_kw):
            spoken.append((text, wait))

        def fake_run(task, _msgs, raw_prompt=None):
            sent_tasks.append((task, raw_prompt))
            return "I see you look focused. Here is help."

        def fake_cap(p):
            Path(p).parent.mkdir(parents=True, exist_ok=True)
            Path(p).write_bytes(b"jpg")

        with mock.patch.object(self.cli, "capture_frame", side_effect=fake_cap), \
             mock.patch.object(self.cli, "observe_user_camera", return_value="Person at desk looking focused."), \
             mock.patch.object(self.cli, "speak", side_effect=fake_speak), \
             mock.patch.object(self.cli, "wait_speaking"), \
             mock.patch.object(self.cli, "_run_sync_task", side_effect=fake_run):
            import contextlib
            self.core.CFG["speak"] = True
            with contextlib.redirect_stdout(out_buf):
                self.cli._camera_command("/camera help me debug", [{"role": "system", "content": "sys"}])

        output = out_buf.getvalue()
        self.assertIn("I can see you.", output)
        self.assertIn("Confirmed: your request has been responded to.", output)
        self.assertIn("[Live camera observation & user emotion]", sent_tasks[0][0])
        self.assertIn("Person at desk looking focused.", sent_tasks[0][0])
        self.assertEqual(sent_tasks[0][1], "help me debug")
        self.assertIn(("I can see you through the camera.", False), spoken)
        self.assertIn(("Your request has been responded to.", True), spoken)

    def test_analyze_voice_cues_extracts_prosody(self):
        import wave
        wav_path = Path(self.ws) / "sample.wav"
        loud = array.array("h", [3000 if i % 20 < 10 else -3000 for i in range(8000)]).tobytes()
        with wave.open(str(wav_path), "wb") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(loud)
        cues = self.media._analyze_voice_cues(wav_path)
        self.assertIn("loud/emphatic energy", cues)
        self.assertIn("duration=0.5s", cues)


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
