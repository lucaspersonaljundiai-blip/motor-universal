import os, tempfile, unittest
from motor import release


class MalformedManifest(unittest.TestCase):
    def test_non_object_manifest_is_rejected_not_crash(self):
        st = tempfile.mkdtemp()
        root = os.path.join(st, "releases", "abcdefabcdef"); os.makedirs(root)
        open(release._seal_path(st, "abcdefabcdef"), "w").write("x")
        for body in ("[]", "1", '"a"', "null"):
            open(os.path.join(root, "MANIFEST.json"), "w").write(body)
            self.assertEqual(release.verify(st, "abcdefabcdef"), ["manifesto_adulterado"])
