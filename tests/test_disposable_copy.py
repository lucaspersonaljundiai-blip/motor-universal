"""A cópia de testes precisa do código-fonte inteiro, mas nunca de arquivos de segredo."""
import os, tempfile, unittest

from motor import sandbox


class DisposableCopyTests(unittest.TestCase):
    def setUp(self):
        self.src = tempfile.mkdtemp()
        for name, text in (("credentials.py", "def get(name):\n    return None\n"),
                           ("leaked_credentials.py", "TOKEN = '" + "gh" + "p_" + "d" * 36 + "'\n"),
                           ("credentials.json", "{}"), (".env", "A=1")):
            with open(os.path.join(self.src, name), "w", encoding="utf-8") as fh:
                fh.write(text)

    def names(self, box):
        self.addCleanup(box.cleanup)
        return sorted(os.listdir(box.path))

    def test_test_copy_has_clean_source_but_no_secrets(self):
        self.assertEqual(self.names(sandbox.disposable_copy(self.src)), ["credentials.py"])

    def test_executor_copy_is_unchanged(self):
        self.assertEqual(self.names(sandbox.Sandbox(self.src)), [])


if __name__ == "__main__":
    unittest.main()
