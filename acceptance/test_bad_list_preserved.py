"""Achado 13: lista de versoes ruins ilegivel nunca e regravada, para nao perder o historico."""
import os, tempfile, unittest

from motor import release


class BadListPreservedTests(unittest.TestCase):
    def test_rollback_keeps_an_unreadable_bad_list(self):
        state = tempfile.mkdtemp(); base = os.path.join(state, "releases"); os.makedirs(base)
        for name, value in (("CURRENT", b"a" * 12), ("PREVIOUS", b"b" * 12), ("BAD", b"\xff\xfe c")):
            with open(os.path.join(base, name), "wb") as fh:
                fh.write(value)
        self.assertEqual(release.rollback(state), (None, None))
        with open(os.path.join(base, "BAD"), "rb") as fh:
            self.assertEqual(fh.read(), b"\xff\xfe c")
        with open(os.path.join(base, "CURRENT"), "rb") as fh:
            self.assertEqual(fh.read(), b"a" * 12)


if __name__ == "__main__":
    unittest.main()
