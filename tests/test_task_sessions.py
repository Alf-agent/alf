import tempfile, unittest
from pathlib import Path
from unittest import mock


def _skill(root, name, desc, triggers, body):
    d = Path(root) / "skills" / name; d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {desc}\ntriggers: {triggers}\n---\n{body}\n", encoding="utf-8")


class TaskSessionTest(unittest.TestCase):
    def setUp(self):
        from alf import cli, memory, reasoning, tasks  # noqa: F401  (cli registers every module)
        self.memory, self.reasoning, self.tasks = memory, reasoning, tasks
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(memory, "MEM_DIR", Path(self.tmp.name)), mock.patch.object(memory, "ROOT", Path(self.tmp.name) / "ws")]
        for p in self.patches: p.start()
        tasks.clear()
        _skill(self.tmp.name, "deploy-blog", "publish the hugo blog to the server", "deploy blog, hugo", "Run hugo, then rsync public/ to the server and verify the site.")
        _skill(self.tmp.name, "make-gif", "animated gif with a moving character", "gif, animation", "Generate a background, then a character, then make_layered_gif.")

    def tearDown(self):
        for p in self.patches: p.stop()
        self.tasks.clear(); self.tmp.cleanup()

    def test_each_request_gets_its_own_conversation(self):
        seen = []
        def fake_tar(agent, msgs, request):
            seen.append([m["content"] for m in msgs if m["role"] == "user"])
            return "done: " + request
        with mock.patch.object(self.reasoning, "think_act_reflect", side_effect=fake_tar):
            self.tasks.run("write a poem about rain", "write a poem about rain")
            self.tasks.run("make a gif of a robot", "make a gif of a robot")
        self.assertEqual(seen[0], ["write a poem about rain"])
        self.assertEqual(seen[1], ["make a gif of a robot"])          # nothing of the first task leaked in
        self.assertEqual(len(self.tasks.SESSIONS), 2)

    def test_follow_up_continues_only_its_own_session(self):
        seen = []
        with mock.patch.object(self.reasoning, "think_act_reflect", side_effect=lambda a, m, r: seen.append([x["content"] for x in m if x["role"] == "user"]) or "ok"):
            first = self.tasks.run("task A", "task A")
            self.tasks.run("task B", "task B")
            sess_a = next(s for s in self.tasks.SESSIONS.values() if s.request == "task A")
            self.tasks.run("[Follow-up to task #1] did it work?", "task A (follow-up)", session=sess_a)
        self.assertEqual(first, "ok")
        self.assertEqual(seen[-1], ["task A", "[Follow-up to task #1] did it work?"])

    def test_skills_are_chosen_strictly_and_locked_per_task(self):
        self.assertEqual(self.memory.select_skills("deploy blog to production"), ["deploy-blog"])
        self.assertEqual(self.memory.select_skills("make an animated gif of a cat"), ["make-gif"])
        self.assertEqual(self.memory.select_skills("write a poem about the server room"), [])   # one shared word is not a match
        sess = self.tasks.new("deploy blog now")
        with self.tasks.activate(sess):
            ctx = self.memory._build_context("deploy blog now")
            sub = self.memory._agent_context("create a gif animation of a robot", "designer")   # a sub-task never pulls in another skill
        self.assertIn("deploy-blog", ctx); self.assertNotIn("make-gif", ctx)
        self.assertNotIn("Other skills", ctx)
        self.assertNotIn("make-gif", sub)
        self.assertEqual(sess.skills, ["deploy-blog"])
        other = self.tasks.new("make a gif animation")
        with self.tasks.activate(other):
            self.assertEqual(self.memory.task_skills("make a gif animation"), ["make-gif"])

    def test_use_skill_adds_to_the_running_task_only(self):
        a, b = self.tasks.new("task one"), self.tasks.new("task two")
        with self.tasks.activate(a):
            self.memory.use_skill("make-gif")
        self.assertEqual(a.skills, ["make-gif"])
        self.assertIsNone(b.skills)

    def test_past_episodes_are_not_injected_by_default(self):
        self.memory._mem_add("episodic", {"id": "x1", "ts": "t", "request": "deploy blog to server yesterday", "lesson": "old lesson about deploy blog"})
        self.assertNotIn("old lesson", self.memory._build_context("deploy blog to server"))


if __name__ == "__main__":
    unittest.main()


class ParallelTasksTest(unittest.TestCase):
    def test_second_request_runs_in_parallel_with_its_own_working_memory(self):
        import importlib
        import threading
        import time
        from unittest import mock
        importlib.import_module("alf.cli")
        session = importlib.import_module("alf.session")
        memory = importlib.import_module("alf.memory")
        started, seen, gate = [], {}, threading.Event()

        def fake_run(text, line, session=None, sid=None):
            memory.WM.clear(); memory.WM["goal"] = line
            started.append(line)
            gate.wait(5)                                   # the first task is still busy when the second arrives
            seen[line] = memory.WM.get("goal")
            return "done " + line
        with mock.patch.object(session.tasks, "run", side_effect=fake_run), mock.patch.object(session, "ui_answer"), \
             mock.patch.object(session, "_say"):
            session.CFG["parallel_tasks"] = 3
            session._enqueue(session.Job("task", "first", "first"))
            session._enqueue(session.Job("task", "second", "second"))
            t0 = time.time()
            while len(started) < 2 and time.time() - t0 < 5: time.sleep(0.02)
            self.assertEqual(sorted(started), ["first", "second"])     # both started before either finished
            gate.set()
            while session.STATE["running"] and time.time() - t0 < 5: time.sleep(0.02)
        self.assertEqual(seen, {"first": "first", "second": "second"})   # no shared working memory
