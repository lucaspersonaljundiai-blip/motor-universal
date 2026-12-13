import unittest


class ReleaseDocTests(unittest.TestCase):
    def test_cycle_is_documented(self):
        text = open("docs/RELEASES.md", encoding="utf-8").read()
        for w in ("release list", "release verify", "release rollback", "PREVIOUS"):
            self.assertIn(w, text)


if __name__ == "__main__":
    unittest.main()
