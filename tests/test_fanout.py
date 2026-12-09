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


class LostAnswer(Runs, World2):
    """The push reached the mailbox but its answer was lost (git exits non-zero). The retry
    must see the files already there and not push them again."""
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 2\n" % MAILBOX_ID).encode()

    def test_fan_05_lost_push_answer_is_not_sent_twice(self):
        import os, shutil
        real = shutil.which("git")
        wrap = self.tmp / "wrap"
        wrap.mkdir()
        marker = self.tmp / "lost-once"
        (wrap / "git").write_text(
            "#!/bin/sh\n"
            "for a in \"$@\"; do if [ \"$a\" = push ] && [ ! -e '%s' ]; then\n"
            "  '%s' \"$@\"; touch '%s'; exit 1; fi; done\n"
            "exec '%s' \"$@\"\n" % (marker, real, marker, real))
        (wrap / "git").chmod(0o755)
        before = int(self.git(self.remote, "rev-list", "--count", self.remote_tip()))
        env = dict(self.env("alice"), PATH="%s:%s" % (wrap, os.environ["PATH"]))
        import subprocess
        p = subprocess.run([CLI, "send", "--to", "bob,carol", "--level", "notify"], input=b"once\n",
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(marker.exists())
        self.assertEqual(int(self.git(self.remote, "rev-list", "--count", self.remote_tip())), before + 1)
        for who in ("bob", "carol"):
            rc, out = self.relevo(who, ["inbox"])
            self.assertEqual(out.count("once"), 1, out)


class Wrapped(Runs, World2):
    """Sends with a stand-in `git` or `ssh-keygen` first on PATH."""
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 2\n" % MAILBOX_ID).encode()

    def wrapped_send(self, program, script, to="bob,carol", body=b"once\n"):
        import os, shutil, subprocess
        real = shutil.which(program)
        wrap = self.tmp / ("wrap-" + program)
        wrap.mkdir()
        (wrap / program).write_text("#!/bin/sh\nREAL='%s'\nCOUNT='%s'\n%s" % (real, self.tmp / "count", script))
        (wrap / program).chmod(0o755)
        env = dict(self.env("alice"), PATH="%s:%s" % (wrap, os.environ["PATH"]))
        return subprocess.run([CLI, "send", "--to", to, "--level", "notify"], input=body,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def commits(self):
        return int(self.git(self.remote, "rev-list", "--count", self.remote_tip()))

    def test_fan_06_last_attempt_lands_with_its_answer_lost(self):
        # Pushes 1-4 are refused without landing; the 5th lands but reports failure.
        before = self.commits()
        p = self.wrapped_send("git", (
            'for a in "$@"; do if [ "$a" = push ]; then\n'
            '  n=$(( $(cat "$COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$COUNT"\n'
            '  if [ $n -lt 5 ]; then exit 1; fi\n'
            '  "$REAL" "$@"; exit 1; fi; done\n'
            'exec "$REAL" "$@"\n'))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual((self.tmp / "count").read_text().strip(), "5")
        self.assertEqual(self.commits(), before + 1)
        sent = self.remote_tip()
        self.assertIn(b"commit " + sent.encode(), p.stdout)

    def test_fan_07_a_failed_second_signature_sends_nothing(self):
        before = self.remote_tip()
        p = self.wrapped_send("ssh-keygen", (
            'for a in "$@"; do if [ "$a" = sign ]; then\n'
            '  n=$(( $(cat "$COUNT" 2>/dev/null || echo 0) + 1 )); echo $n > "$COUNT"\n'
            '  if [ $n -eq 2 ]; then exit 1; fi; fi; done\n'
            'exec "$REAL" "$@"\n'))
        self.assertNotEqual(p.returncode, 0)
        self.assertEqual(self.remote_tip(), before)
        for who in ("bob", "carol"):
            rc, out = self.relevo(who, ["inbox"])
            self.assertNotIn("once", out)

    def test_fan_08_a_bad_byte_in_a_pinned_comment_changes_nothing(self):
        pinned = self.tmp / "bob" / "pinned_allowed_signers"
        lines = pinned.read_bytes().split(b"\n")
        lines[0] += b" comment-\xff"
        pinned.write_bytes(b"\n".join(lines))
        rc, out = self.relevo("alice", ["send", "--to", "bob", "--level", "notify"], b"still trusted\n")
        self.assertEqual(rc, 0, out)
        rc, out = self.relevo("bob", ["inbox"])
        self.assertIn("still trusted", out)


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
