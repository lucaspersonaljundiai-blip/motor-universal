import json, os, subprocess, sys, tempfile, unittest

from motor import issues
from motor.db import Db

ADD = ("import sys\nfrom motor import issues\nfrom motor.db import Db\ndb=Db(sys.argv[1])\n"
       "for i in range(150): issues.note(db, int(sys.argv[2]), sys.argv[3] + str(i))\n")


class ConcurrentNotesTests(unittest.TestCase):
    def test_no_note_is_lost_between_processes(self):
        path = os.path.join(tempfile.mkdtemp(), "m.db")
        db = Db(path); self.addCleanup(db.close)
        iid = issues.open_issue(db, "ERRO", "x")
        ps = [subprocess.Popen([sys.executable, "-c", ADD, path, str(iid), tag], cwd=os.getcwd()) for tag in "abc"]
        for p in ps:
            self.assertEqual(p.wait(timeout=120), 0)
        history = json.loads(db.one("SELECT history FROM issues WHERE id=?", (iid,))["history"])
        self.assertEqual(len(history), 451)


if __name__ == "__main__":
    unittest.main()
