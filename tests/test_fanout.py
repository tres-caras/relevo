"""1:n sending: `relevo send --to bob,carol` writes one signed message per recipient, in one
commit, and each recipient verifies only their own copy."""
import unittest

from test_relevo import CLI
from v2world import MAILBOX_ID, World2


class Runs:
    def relevo(self, person, args, input=b""):
        p = self.cli(person, *args, input=input)
        return p.returncode, p.stdout + p.stderr


class FanOut(Runs, World2):
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 2\n" % MAILBOX_ID).encode()

    def fan(self, to, body="for both of you\n", person="alice"):
        return self.relevo(person, ["send", "--to", to, "--level", "notify"], input=body.encode())

    def commits(self):
        return self.git(self.remote, "rev-list", "--count", self.remote_tip())

    def test_fan_01_one_commit_one_copy_each(self):
        before = int(self.commits())
        rc, out = self.fan("bob,carol")
        self.assertEqual(rc, 0, out)
        self.assertEqual(int(self.commits()), before + 1)
        files = self.git(self.remote, "show", "--name-only", "--format=", self.remote_tip()).split()
        self.assertEqual(len(files), 4, files)
        self.assertEqual(len([f for f in files if f.startswith("msg/bob/")]), 2)
        self.assertEqual(len([f for f in files if f.startswith("msg/carol/")]), 2)
        ids = sorted(f.split("/")[2][:-3] for f in files if f.endswith(".md"))
        self.assertNotEqual(ids[0], ids[1])
        for who in ("bob", "carol"):
            rc, out = self.relevo(who, ["inbox"])
            self.assertIn("for both of you", out)
            self.assertIn('to="%s"' % who, out)
            self.assertNotIn("Rejected", out)

    def test_fan_02_refused_before_anything_is_written(self):
        tip = self.remote_tip()
        for to in ("bob,bob", "bob,", ",bob", "bob, carol", "bob;carol",
                   ",".join("p%d" % i for i in range(21))):
            rc, out = self.fan(to)
            self.assertNotEqual(rc, 0, to)
        self.assertEqual(self.remote_tip(), tip)

    def test_fan_03_twenty_is_allowed(self):
        rc, out = self.fan(",".join("p%02d" % i for i in range(20)))
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count("sent "), 20)


class FanOutFormat1(Runs, World2):
    """A mailbox still in format 1: a v1 receiver accepts only a commit adding one file."""

    def test_fan_04_needs_format_2(self):
        tip = self.remote_tip()
        rc, out = self.relevo("alice", ["send", "--to", "bob,carol", "--level", "notify"], input=b"x\n")
        self.assertNotEqual(rc, 0)
        self.assertIn("needs format 2", out)
        self.assertEqual(self.remote_tip(), tip)
        rc, out = self.relevo("alice", ["send", "--to", "bob", "--level", "notify"], input=b"x\n")
        self.assertEqual(rc, 0, out)


if __name__ == "__main__":
    unittest.main()
