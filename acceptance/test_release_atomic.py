import os, tempfile, unittest
from unittest import mock

from motor import release


class AtomicControlFileTests(unittest.TestCase):
    def test_interrupted_write_keeps_the_previous_content(self):
        st = tempfile.mkdtemp()
        release._write(st, "CURRENT", "aaaaaaaaaaaa")
        with mock.patch("os.replace", side_effect=OSError("queda")), self.assertRaises(OSError):
            release._write(st, "CURRENT", "bbbbbbbbbbbb")
        self.assertEqual(release._read(st, "CURRENT"), "aaaaaaaaaaaa")
        self.assertEqual(os.listdir(os.path.join(st, "releases")), ["CURRENT"])   # sem temporário esquecido


if __name__ == "__main__":
    unittest.main()
