import tempfile, unittest


class Smoke(unittest.TestCase):
    def test_tools_registered(self):
        from alf import cli, core
        self.assertGreater(len(core.REG), 20)

    def test_workspace_guard(self):
        from alf import core
        core.set_root(tempfile.mkdtemp())
        with self.assertRaises(ValueError): core.safe("../../etc/passwd")


if __name__ == "__main__":
    unittest.main()
