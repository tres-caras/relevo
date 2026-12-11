"""Sending format 2 (format-v2.md, section 5): the mailbox's `format` and the sender's floor
decide, format 2 is bound to the local mailbox pin, and nothing falls back to format 1.
Run: python3 -m unittest discover -s tests -v"""
import json
import subprocess

import os
import tempfile

from test_relevo import CLI, HOOK_START, load_module
from test_v2 import old_binary
from v2world import MAILBOX_ID, OTHER_ID, World2

RELEASE_020 = "8665bc0"   # main after milestone 3: the 0.2.0 plugin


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
        self.assertEqual(self.cfg("alice")["sender_format"], 2)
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

    def test_v2_68_dry_run_does_not_fetch_and_records_nothing(self):
        self.set_format(2)
        self.hook("alice")   # alice's last fetched tip asks for format 2
        local = self.git(str(self.tmp / "alice" / "mailbox.git"), "rev-parse", "refs/remotes/origin/main")
        self.set_format(1)   # the remote moved on; a dry run must not see it
        before = self.remote_tip()
        cfg_before = (self.tmp / "alice" / "config.json").read_text()
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--dry-run", input=b"prueba\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 2", p.stdout)
        self.assertIn("relevo: 2\nmailbox: " + MAILBOX_ID, p.stdout)
        self.assertEqual(self.remote_tip(), before)
        self.assertEqual(self.git(str(self.tmp / "alice" / "mailbox.git"), "rev-parse", "refs/remotes/origin/main"),
                         local, "a dry run does not fetch")
        self.assertEqual((self.tmp / "alice" / "config.json").read_text(), cfg_before)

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

    def test_v2_73_a_mailbox_file_that_is_too_large_or_not_a_file_stops_sending(self):
        self.set_format(None, raw=mailbox_file(1) + b"#" * 300000)
        self.send_fails("alice", "malformed")
        self.assertIn("sending:    BLOCKED", self.cli("alice", "status").stdout)
        self.forge({".relevo/mailbox": ("100644", None), ".relevo/mailbox/x": ("100644", b"x\n")})
        self.send_fails("alice", "malformed")

    def test_v2_74_the_floor_and_the_pin_are_read_again_before_each_attempt(self):
        m = load_module()
        os.environ["RELEVO_HOME"] = str(self.tmp / "alice")
        try:
            cfg = m.Cfg().load()   # floor 1 in memory
            self.write_cfg("alice", sender_format=2)   # another send raised it meanwhile
            self.hook("alice")
            fmt, said, pin = m.decide_format(cfg, m.local_tip(cfg))
            self.assertEqual((fmt, said, pin), (2, 1, MAILBOX_ID))
            # a command that read the config before the floor rose does not undo it
            stale = m.Cfg().load()
            stale.data["sender_format"] = 1
            self.write_cfg("alice", sender_format=2)
            m.update_config(stale, delivery="notice")
            self.assertEqual(self.cfg("alice")["sender_format"], 2)
            self.assertEqual(self.cfg("alice")["delivery"], "notice")
            m.update_config(stale, sender_format=1)
            self.assertEqual(self.cfg("alice")["sender_format"], 2, "it never goes down")
        finally:
            del os.environ["RELEVO_HOME"]

    def test_v2_78_a_retry_after_a_new_pin_builds_and_signs_for_the_new_id(self):
        self.set_format(2)
        self.hook("alice")
        m = load_module()
        os.environ["RELEVO_HOME"] = str(self.tmp / "alice")
        try:
            cfg = m.Cfg().load()
            tip_a = m.local_tip(cfg)
            self.set_format(2, mid=OTHER_ID)   # the team changed the id...
            self.hook("alice")
            tip_b = m.local_tip(cfg)
            seen = []

            def fake_publish(cfg_, make_files, message, attempts=5):
                seen.append(make_files(tip_a))                  # first attempt, pin A; the push "fails"
                self.write_cfg("alice", mailbox_id=OTHER_ID)    # ...and the person ran reset-mailbox-id
                seen.append(make_files(tip_b))
                return "0" * 40, 2

            m.publish = fake_publish
            m.send_message(cfg, "bob", "notify", b"reintento\n")
            first = [v for k, v in seen[0].items() if k.endswith(".md")][0].decode()
            second = [v for k, v in seen[1].items() if k.endswith(".md")][0].decode()
            self.assertIn("mailbox: " + MAILBOX_ID, first)
            self.assertIn("mailbox: " + OTHER_ID, second)
            self.assertNotEqual([v for k, v in seen[0].items() if k.endswith(".sig")],
                                [v for k, v in seen[1].items() if k.endswith(".sig")])
            # and a pin that does not match the tip is refused, never built
            self.write_cfg("alice", mailbox_id=MAILBOX_ID)
            with self.assertRaises(m.Fail):
                m.decide_format(cfg, tip_b)
        finally:
            del os.environ["RELEVO_HOME"]

    def test_v2_76_a_key_held_by_the_agent_as_key_colon_colon_signs_format_2(self):
        agent = subprocess.run(["ssh-agent", "-s"], stdout=subprocess.PIPE).stdout.decode()
        env = dict(x.split("=", 1) for x in agent.replace(";", "\n").split("\n") if "=" in x and "SSH_" in x)
        env = {k.strip(): v.strip() for k, v in env.items()}
        try:
            subprocess.run(["ssh-add", "-q", self.keys["alice"]], env=dict(os.environ, **env), check=True,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            with open(self.keys["alice"] + ".pub") as f:
                pub = " ".join(f.read().split()[:2])
            self.write_cfg("alice", signing_key="key::" + pub)
            self.set_format(2)
            e = dict(self.env("alice"), SSH_AUTH_SOCK=env["SSH_AUTH_SOCK"])
            p = subprocess.run([CLI, "send", "--to", "bob", "--level", "notify"], input=b"desde el agente\n",
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertIn(b"format 2", p.stdout)
            self.assertIn("desde el agente", self.context(self.hook("bob")))
        finally:
            subprocess.run(["kill", env.get("SSH_AGENT_PID", "0")], stderr=subprocess.PIPE)

    # ---- the sender's own key, as the mailbox sees it -------------------------------
    def drop_line(self, person):
        cur = self.show(".relevo/allowed_signers").decode()
        keep = "".join(l + "\n" for l in cur.split("\n") if l and not l.startswith(person + " "))
        self.forge({".relevo/allowed_signers": ("100644", keep.encode())}, msg="drop %s" % person)

    def pub(self, person):
        return tuple(open(self.keys[person] + ".pub").read().split()[:2])

    def test_v2_79_a_sender_not_in_the_list_is_warned_and_the_message_shows_once_it_is_back(self):
        cur = self.show(".relevo/allowed_signers").decode()
        self.drop_line("alice")
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"esperando la linea\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("warning: alice is not in the mailbox's .relevo/allowed_signers yet", p.stderr)
        self.assertIn("hold this message unseen", p.stderr)
        self.assertEqual(p.stderr.count("warning: alice is not"), 1)
        self.assertNotIn("esperando la linea", self.context(self.hook("bob")))       # held, as the warning says
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--dry-run", input=b"x\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("not in the mailbox's .relevo/allowed_signers yet", p.stderr)
        self.assertIn("dry run", p.stderr)
        self.forge({".relevo/allowed_signers": ("100644", cur.encode())}, msg="line back")
        self.assertIn("esperando la linea", self.context(self.hook("bob")))          # not lost
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"ya esta\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("warning", p.stderr)

    def test_v2_80_a_key_other_than_the_listed_one_is_warned(self):
        self.write_cfg("alice", signing_key=self.keys["mallory"])
        self.set_format(2)
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"con otra clave\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("the mailbox lists another key for alice (%s)" % self.fingerprint("alice"), p.stderr)
        self.assertIn("signed with %s" % self.fingerprint("mallory"), p.stderr)
        self.assertIn(str(self.tmp / "alice" / "config.json"), p.stderr)

    def test_v2_81_a_revoked_key_sends_nothing_from_the_mailbox_or_the_local_list(self):
        self.set_format(2)
        self.forge({".relevo/revoked_keys": ("100644", ("%s %s\n" % self.pub("alice")).encode())}, msg="revoke")
        self.send_fails("alice", "is revoked", self.fingerprint("alice"), "Nothing was sent",
                        str(self.tmp / "alice" / "config.json"))
        sent = self.tmp / "alice" / "sent.json"
        self.assertEqual(json.loads(sent.read_text()) if sent.exists() else {}, {})   # the note is taken back
        self.assertEqual(self.cfg("alice").get("sender_format", 1), 1)                # the floor did not move
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--dry-run", input=b"x\n")
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("is revoked", p.stderr)
        # Only on this machine: alice's client saw the revocation once (her hook merges it into her
        # local list), then someone deleted the line from the mailbox. The local list keeps it.
        self.hook("alice")
        self.forge({".relevo/revoked_keys": ("100644", b"")}, msg="unrevoke")
        self.assertIn("%s %s" % self.pub("alice"), (self.tmp / "alice" / "revoked_keys").read_text())
        self.send_fails("alice", "is revoked")

    def test_v2_82_a_key_listed_under_two_names_is_warned(self):
        cur = self.show(".relevo/allowed_signers").decode()
        line = 'alicia namespaces="git" %s %s\n' % self.pub("alice")
        self.forge({".relevo/allowed_signers": ("100644", (cur + line).encode())}, msg="two names")
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"dos nombres\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("listed under two names", p.stderr)

    def test_v2_83_a_key_without_a_pub_file_is_not_checked_and_still_sends(self):
        # Reading the public half of a private key alone takes ssh-keygen, which may ask for a
        # passphrase: the check is skipped with a note, and the send goes on as before.
        os.rename(self.keys["alice"] + ".pub", self.keys["alice"] + ".pub.away")
        self.drop_line("alice")
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"sin pub\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("could not read the public half of your signing key", p.stderr)
        self.assertNotIn("warning", p.stderr)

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
        # the same home, now on the current binary, delivers it once
        self.assertIn("solo para 0.2", self.context(self.hook("bob")))
        self.assertIsNone(self.hook("bob"))

    def test_v2_77_a_020_receiver_gets_what_a_format_2_sender_sends(self):
        old020 = old_binary(self.tmp / "relevo-0.2.0", commit=RELEASE_020)
        if old020 is None:
            self.skipTest("no git history with the 0.2.0 binary")
        self.set_format(2)
        mid = self.send("alice", "bob", "para la 0.2.0")
        p = subprocess.run([old020, "hook"], input=HOOK_START.encode(), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=self.env("bob"))
        self.assertEqual(p.returncode, 0, p.stderr)
        ctx = json.loads(p.stdout)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("para la 0.2.0", ctx)
        self.assertIn('id="%s"' % mid, ctx)
