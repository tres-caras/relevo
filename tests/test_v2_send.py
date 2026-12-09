"""Sending format 2 (format-v2.md, section 5): the mailbox's `format` and the sender's floor
decide, format 2 is bound to the local mailbox pin, and nothing falls back to format 1.
Run: python3 -m unittest discover -s tests -v"""
import json
import subprocess

from test_relevo import HOOK_START
from test_v2 import old_binary
from v2world import MAILBOX_ID, OTHER_ID, World2


def mailbox_file(fmt, mid=MAILBOX_ID):
    return ("relevo-mailbox: 2\nid: %s\nformat: %s\n" % (mid, fmt)).encode()


class SendWorld(World2):
    def set_format(self, fmt, mid=MAILBOX_ID, raw=None):
        self.forge({".relevo/mailbox": ("100644", raw if raw is not None else mailbox_file(fmt, mid))})

    def tree(self):
        tip = self.remote_tip()
        return self.git(self.scratch, "ls-tree", "-r", "--name-only", tip).split("\n")

    def show(self, path):
        return subprocess.run(["git", "--git-dir", str(self.remote), "show", "main:" + path],
                              stdout=subprocess.PIPE, env=self.gitenv).stdout

    def cfg(self, person):
        return json.loads((self.tmp / person / "config.json").read_text())

    def write_cfg(self, person, **kw):
        d = self.cfg(person)
        for k, v in kw.items():
            if v is None:
                d.pop(k, None)
            else:
                d[k] = v
        (self.tmp / person / "config.json").write_text(json.dumps(d))

    def send_fails(self, person, *needles):
        before = self.remote_tip()
        p = self.cli(person, "send", "--to", "bob", "--level", "notify", input=b"no deberia salir\n")
        self.assertNotEqual(p.returncode, 0, p.stdout)
        for n in needles:
            self.assertIn(n, p.stderr)
        self.assertEqual(self.remote_tip(), before, "nothing may be pushed")
        return p


class TestSendV2(SendWorld):
    def test_v2_60_a_format_1_mailbox_still_gets_format_1(self):
        mid = self.send("alice", "bob", "sigue en v1")
        self.assertIn("inbox/bob/%s.md" % mid, self.tree())
        self.assertFalse([p for p in self.tree() if p.startswith("msg/")])
        self.assertEqual(self.cfg("alice").get("sender_format", 1), 1)

    def test_v2_61_format_2_writes_the_file_and_its_signature_in_one_signed_commit(self):
        self.set_format(2)
        p = self.cli("alice", "send", "--to", "bob", "--level", "suggest", input=b"hola en v2\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 2", p.stdout)
        mid = p.stdout.split()[1]
        md, sig = "msg/bob/%s.md" % mid, "msg/bob/%s.sig" % mid
        changed = self.git(self.scratch, "show", "--name-only", "--format=", self.remote_tip()).split()
        self.assertEqual(sorted(changed), sorted([md, sig]))
        self.assertFalse([x for x in self.tree() if x.startswith("inbox/")])
        lines = self.show(md).decode().split("\n")
        self.assertEqual(lines[0:5], ["relevo: 2", "mailbox: " + MAILBOX_ID, "from: alice", "to: bob", "id: " + mid])
        self.assertTrue(lines[5].startswith("expires: ") and lines[6].startswith("created: "))
        self.assertEqual(lines[7:10], ["level: suggest", "---", "hola en v2"])
        self.assertTrue(self.show(sig).startswith(b"-----BEGIN SSH SIGNATURE-----"))
        commit = self.remote_tip()
        self.assertIn("gpgsig", self.git(self.scratch, "cat-file", "commit", commit))
        self.assertEqual(self.cfg("alice")["sender_format"], 2)
        out = self.hook("bob")
        self.assertIn("hola en v2", self.context(out))
        self.assertIn('id="%s"' % mid, self.context(out))
        self.assertIsNone(self.hook("bob"))
        self.assertIn(mid + " (v2)", self.log("bob"))

    def test_v2_62_the_signature_is_in_the_relevo_msg_namespace_over_the_exact_bytes(self):
        self.set_format(2)
        mid = self.send("alice", "bob", "firmado")
        d = self.tmp / "chk"
        d.mkdir()
        with open(self.keys["alice"] + ".pub") as f:
            pub = " ".join(f.read().split()[:2])
        (d / "signers").write_text('alice namespaces="relevo-msg" %s\n' % pub)
        (d / "m.sig").write_bytes(self.show("msg/bob/%s.sig" % mid))
        data = self.show("msg/bob/%s.md" % mid)
        ok = subprocess.run(["ssh-keygen", "-Y", "verify", "-n", "relevo-msg", "-I", "alice", "-f",
                             str(d / "signers"), "-s", str(d / "m.sig")], input=data,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual(ok.returncode, 0, ok.stderr)
        bad = subprocess.run(["ssh-keygen", "-Y", "verify", "-n", "git", "-I", "alice", "-f",
                              str(d / "signers"), "-s", str(d / "m.sig")], input=data,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotEqual(bad.returncode, 0)

    def test_v2_63_the_floor_never_goes_down(self):
        self.set_format(2)
        self.send("alice", "bob", "primero")
        self.set_format(1)
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"segundo\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 2", p.stdout)
        self.assertIn("it never goes back", p.stderr)
        self.assertFalse([x for x in self.tree() if x.startswith("inbox/")])
        st = self.cli("alice", "status").stdout
        self.assertIn("sending:    format 2 (WARNING: the mailbox says format 1", st)
        # a client that never saw format 2 keeps sending 1
        self.assertIn("sending:    format 1", self.cli("carol", "status").stdout)

    def test_v2_64_format_2_without_a_pin_refuses_and_never_falls_back(self):
        self.set_format(2)
        self.write_cfg("alice", mailbox_id=None)
        self.send_fails("alice", "no valid mailbox id pinned", "relevo trust")
        self.write_cfg("alice", mailbox_id="NOT-HEX")
        self.send_fails("alice", "no valid mailbox id pinned")
        self.assertIn("sending:    BLOCKED", self.cli("alice", "status").stdout)

    def test_v2_65_a_mailbox_id_that_differs_from_the_pin_refuses(self):
        self.set_format(2, mid=OTHER_ID)
        self.send_fails("alice", OTHER_ID, MAILBOX_ID, "reset-mailbox-id")

    def test_v2_66_an_unknown_format_or_a_malformed_file_stops_sending(self):
        self.set_format(3)
        self.send_fails("alice", "format 3", "update Relevo")
        self.set_format(None, raw=b"relevo-mailbox: 2\nid: %s\nformat: dos\n" % MAILBOX_ID.encode())
        self.send_fails("alice", "malformed")
        self.set_format(None, raw=b"cualquier cosa\n")
        self.send_fails("alice", "malformed")
        self.assertEqual(self.cfg("alice").get("sender_format", 1), 1)

    def test_v2_67_with_the_floor_at_2_a_removed_mailbox_file_still_sends_2_to_the_pin(self):
        self.set_format(2)
        self.send("alice", "bob", "uno")
        self.forge({".relevo/mailbox": ("100644", None)})
        mid = self.send("alice", "bob", "dos")
        self.assertIn("msg/bob/%s.md" % mid, self.tree())
        self.assertIn("mailbox: " + MAILBOX_ID, self.show("msg/bob/%s.md" % mid).decode())

    def test_v2_68_dry_run_uses_the_last_fetched_tip_and_records_nothing(self):
        self.set_format(2)
        self.cli("alice", "status")
        self.hook("alice")   # fetch, so the local tip has the format 2 file
        before = self.remote_tip()
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--dry-run", input=b"prueba\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 2", p.stdout)
        self.assertIn("relevo: 2\nmailbox: " + MAILBOX_ID, p.stdout)
        self.assertEqual(self.remote_tip(), before)
        self.assertEqual(self.cfg("alice").get("sender_format", 1), 1)

    def test_v2_69_a_receiver_with_min_format_2_gets_what_a_format_2_sender_sends(self):
        self.set_format(2)
        self.write_cfg("bob", min_format=2)
        self.send("alice", "bob", "con piso 2")
        self.assertIn("con piso 2", self.context(self.hook("bob")))

    def test_v2_70_a_bad_sender_format_in_the_config_fails_closed(self):
        for bad in (3, 0, "2", True):
            self.write_cfg("alice", sender_format=bad)
            p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"x\n")
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("invalid", p.stderr)

    def test_v2_71_the_v2_header_counts_toward_the_size_limit(self):
        body = "\u20ac" * 5406 + "a\n"   # 16220 bytes: fits with the v1 header, not with the v2 one
        self.send("alice", "bob", body)
        self.set_format(2)
        before = self.remote_tip()
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=body.encode())
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("too long", p.stderr)
        self.assertEqual(self.remote_tip(), before)

    def test_v2_72_a_failed_signature_sends_nothing(self):
        self.set_format(2)
        self.write_cfg("alice", signing_key=str(self.tmp / "no-such-key"))
        self.send_fails("alice", "could not sign")


class TestSendWithRelease011(SendWorld):
    def setUp(self):
        SendWorld.setUp(self)
        self.old = old_binary(self.tmp / "relevo-0.1.1")
        if self.old is None:
            self.skipTest("no git history with the 0.1.1 binary")

    def test_v2_75_a_011_receiver_ignores_what_a_format_2_sender_sends(self):
        self.set_format(2)
        mid = self.send("alice", "bob", "solo para 0.2")
        p = subprocess.run([self.old, "hook"], input=HOOK_START.encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=self.env("bob"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn(b"solo para 0.2", p.stdout)
        st = json.loads((self.tmp / "bob" / "state.json").read_text())
        self.assertFalse([k for k in st["seen"] if mid in k], st["seen"])
        # the same home, back on 0.2.0, delivers it once
        self.assertIn("solo para 0.2", self.context(self.hook("bob")))
        self.assertIsNone(self.hook("bob"))
