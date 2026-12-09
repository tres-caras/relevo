"""Shared helpers for the format v2 and doorbell tests (not a test module itself).

World2 is the World of test_relevo.py with a `.relevo/mailbox` file in the seed and every
person set up with `relevo init --mailbox-id`. `put2` writes a v2 message and its signature
straight into the remote, the way an honest or a dishonest writer could.
"""
import os
import select
import subprocess
import time
from datetime import datetime, timedelta, timezone

from test_relevo import CLI, PEOPLE, World, new_id, stamp

MAILBOX_ID = "7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e"
OTHER_ID = "0123456789abcdef0123456789abcdef"


def message2(frm, to, mid=None, created=None, expires=None, level="notify", body="hello\n",
             mailbox=MAILBOX_ID, version=2, extra_head="", envelope=None):
    """Bytes of a v2 message file. `envelope` replaces the six envelope lines verbatim."""
    created = created or datetime.now(timezone.utc)
    expires = expires or created + timedelta(days=7)
    mid = mid or new_id()
    env = envelope if envelope is not None else (
        "relevo: %d\nmailbox: %s\nfrom: %s\nto: %s\nid: %s\nexpires: %s\n"
        % (version, mailbox, frm, to, mid, stamp(expires)))
    text = env + "created: %s\nlevel: %s\n%s---\n%s" % (stamp(created), level, extra_head, body)
    return mid, text.encode()


class World2(World):
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 1\n" % MAILBOX_ID).encode()

    def setUp(self):
        # World.setUp seeds and runs init for everyone; add the mailbox file to the seed first.
        orig_forge = self.forge

        def forge_seed(files, **kw):
            if kw.get("msg") == "seed":
                files = dict(files)
                files[".relevo/mailbox"] = ("100644", self.MAILBOX_FILE)
            return orig_forge(files, **kw)

        self.forge = forge_seed
        try:
            World.setUp(self)
        finally:
            del self.forge

    def init_person(self, n):
        rc, out = self.run_tty(n, ["init", "--remote", str(self.remote), "--me", n,
                                   "--signing-key", self.keys[n], "--mailbox-id", MAILBOX_ID], "trust")
        self.assertEqual(rc, 0, out)

    # ---- v2 helpers ---------------------------------------------------------------
    def sign2(self, data, key_of, namespace="relevo-msg"):
        """ssh-keygen -Y sign over the exact bytes; returns the .sig bytes."""
        d = self.tmp / ("sig-" + os.urandom(4).hex())
        d.mkdir()
        f = d / "m.md"
        f.write_bytes(data)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-n", namespace, "-f", self.keys[key_of], str(f)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return (d / "m.md.sig").read_bytes()

    def put2(self, frm, to, key_of, folder=None, name=None, sig=None, sig_mode="100644", md_mode="100644",
             no_sig=False, namespace="relevo-msg", commit_key=None, **kw):
        """Write msg/<folder>/<name>.md and .sig in one commit; returns the id."""
        mid, data = message2(frm, to, **kw)
        if sig is None and not no_sig:
            sig = self.sign2(data, key_of, namespace)
        folder = folder or to
        name = name or mid
        files = {"msg/%s/%s.md" % (folder, name): (md_mode, data)}
        if not no_sig:
            files["msg/%s/%s.sig" % (folder, name)] = (sig_mode, sig)
        self.forge(files, key=self.keys[commit_key] if commit_key else None)
        return mid

    def run_tty_answers(self, person, args, answers, timeout=60):
        """Like run_tty, with one answer per prompt that ends in "to continue"."""
        master, slave = os.openpty()
        p = subprocess.Popen([CLI] + list(args), stdin=slave, stdout=slave, stderr=slave,
                             env=self.env(person), close_fds=True)
        os.close(slave)
        out, given, end = b"", 0, time.time() + timeout
        while time.time() < end:
            r, _, _ = select.select([master], [], [], 0.2)
            if r:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break
                if not chunk:
                    break
                out += chunk
                if given < len(answers) and out.count(b"to continue") > given:
                    os.write(master, answers[given].encode() + b"\n")
                    given += 1
            elif p.poll() is not None:
                break
        else:
            p.kill()
            self.fail("tty command timed out: %s" % out)
        p.wait()
        os.close(master)
        return p.returncode, out.decode("utf-8", "replace")
