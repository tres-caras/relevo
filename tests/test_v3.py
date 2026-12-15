"""Format 3: the level, `re` and the body encrypted with age to the recipient's SSH keys
(docs/encryption.md, docs/protocol.md sections 4.1, 5 and 8). Needs `age` on PATH.
Run: python3 -m unittest discover -s tests -v"""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

from test_relevo import CLI, HOOK_PROMPT, HOOK_START, load_module
from test_v2 import old_binary
from test_v2_send import SendWorld
from v2world import MAILBOX_ID

RELEASE_060 = "57cd182"   # main at 0.6.0: a reader that does not know format 3


@unittest.skipUnless(shutil.which("age"), "age is not installed")
class TestEncrypted(SendWorld):
    def files_of(self, mid, to="bob"):
        return self.show("msg/%s/%s.md" % (to, mid)), self.show("msg/%s/%s.sig" % (to, mid))

    def age_decrypt(self, data, person):
        return subprocess.run(["age", "-d", "-i", self.keys[person]], input=data, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)

    def all_blobs(self):
        """Every blob in the mailbox's history, as bytes."""
        objs = self.git(self.scratch, "rev-list", "--objects", "--all").split("\n")
        out = b""
        for line in objs:
            sha = line.split(" ")[0]
            if sha and self.git(self.scratch, "cat-file", "-t", sha) == "blob":
                out += subprocess.run(["git", "--git-dir", str(self.remote), "cat-file", "blob", sha],
                                      stdout=subprocess.PIPE, env=self.gitenv).stdout
        return out

    def test_v3_01_format_3_mailbox_encrypts_and_bob_reads_it(self):
        self.set_format(3)
        secret = "la clave de staging es otra-cosa-42"
        p = self.cli("alice", "send", "--to", "bob", "--level", "suggest", input=(secret + "\n").encode())
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 3, encrypted", p.stdout)
        mid = p.stdout.split()[1]
        md, sig = self.files_of(mid)
        lines = md.decode().split("\n")
        self.assertEqual(lines[:5], ["relevo: 3", "mailbox: " + MAILBOX_ID, "from: alice", "to: bob", "id: " + mid])
        self.assertTrue(lines[5].startswith("expires: ") and lines[6].startswith("created: "))
        self.assertEqual(lines[7:9], ["---", "-----BEGIN AGE ENCRYPTED FILE-----"])
        self.assertNotIn(b"level", md)
        self.assertTrue(sig.startswith(b"-----BEGIN SSH SIGNATURE-----"))
        self.git(self.scratch, "fetch", "-q", str(self.remote), "+refs/heads/*:refs/heads/*")
        self.assertNotIn(secret.encode(), self.all_blobs(), "the text must not be in the repository")
        self.assertEqual(self.cfg("alice")["sender_format"], 3)
        out = self.hook("bob")
        ctx = self.context(out)
        self.assertIn(secret, ctx)
        self.assertIn('level="suggest"', ctx)
        self.assertIn('encrypted="yes"', ctx)
        self.assertIsNone(self.hook("bob"))
        # the sealed text is padded and repeats the binding
        plain = self.age_decrypt(md[md.index(b"-----BEGIN AGE"):], "bob").stdout
        self.assertEqual(len(plain) % 512, 0)
        self.assertTrue(plain.startswith(("relevo: 3\nmailbox: %s\nfrom: alice\nto: bob\nid: %s\nlevel: suggest\n---\n"
                                          % (MAILBOX_ID, mid)).encode()))
        # not encrypted to the sender
        self.assertNotEqual(self.age_decrypt(md[md.index(b"-----BEGIN AGE"):], "alice").returncode, 0)

    def test_v3_02_encrypt_flag_on_a_format_2_mailbox_does_not_raise_the_floor(self):
        self.set_format(2)
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--encrypt", input=b"solo esta\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 3, encrypted", p.stdout)
        self.assertEqual(self.cfg("alice")["sender_format"], 2)
        self.assertNotIn("never goes back", p.stderr)
        self.assertIn("solo esta", self.context(self.hook("bob")))
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=b"en claro\n")
        self.assertIn("format 2", p.stdout)

    def test_v3_03_one_to_many_each_copy_opens_only_for_its_reader(self):
        self.set_format(3)
        p = self.cli("alice", "send", "--to", "bob,carol", "--level", "notify", input=b"para los dos\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        ids = re.findall(r"sent (\S+) to (\w+)", p.stdout)
        self.assertEqual([to for _, to in ids], ["bob", "carol"])
        for mid, to in ids:
            md, _ = self.files_of(mid, to)
            armor = md[md.index(b"-----BEGIN AGE"):]
            other = "carol" if to == "bob" else "bob"
            self.assertEqual(self.age_decrypt(armor, to).returncode, 0)
            self.assertIn(b"no identity matched", self.age_decrypt(armor, other).stderr)
        self.assertIn("para los dos", self.context(self.hook("bob")))
        self.assertIn("para los dos", self.context(self.hook("carol")))

    def test_v3_04_a_key_only_in_the_mailbox_is_never_encrypted_to(self):
        # mallory adds a line under bob's name; alice never pinned it
        self.set_format(3)
        lines = self.show(".relevo/allowed_signers").decode()
        evil = self.cli("mallory", "line", "--me", "bob", "--signing-key", self.keys["mallory"]).stdout
        self.forge({".relevo/allowed_signers": ("100644", (lines + evil).encode())})
        mid = self.send("alice", "bob", "solo para bob")
        md, _ = self.files_of(mid)
        armor = md[md.index(b"-----BEGIN AGE"):]
        self.assertIn(b"no identity matched", self.age_decrypt(armor, "mallory").stderr)
        self.assertEqual(self.age_decrypt(armor, "bob").returncode, 0)

    def test_v3_05_no_trusted_key_for_the_recipient_sends_nothing(self):
        self.set_format(3)
        pinned = self.tmp / "alice" / "pinned_allowed_signers"
        pinned.write_text("".join(l + "\n" for l in pinned.read_text().split("\n") if l and not l.startswith("bob ")))
        self.send_fails("alice", "no trusted key for bob", "Nothing was sent")
        # and never falls back to the clear
        self.assertFalse([x for x in self.tree() if x.startswith("msg/bob/")])

    def test_v3_06_a_recipient_with_only_keys_age_cannot_use(self):
        self.set_format(3)
        k = self.tmp / "keys" / "bob-ecdsa"
        subprocess.run(["ssh-keygen", "-q", "-t", "ecdsa", "-N", "", "-f", str(k)], check=True)
        with open(str(k) + ".pub") as fh:
            t, b = fh.read().split()[:2]
        line = 'bob namespaces="git" %s %s\n' % (t, b)
        keep = [l for l in self.show(".relevo/allowed_signers").decode().split("\n") if l and not l.startswith("bob ")]
        self.forge({".relevo/allowed_signers": ("100644", ("\n".join(keep) + "\n" + line).encode())})
        pinned = self.tmp / "alice" / "pinned_allowed_signers"
        pinned.write_text("".join(l + "\n" for l in pinned.read_text().split("\n") if l and not l.startswith("bob "))
                          + line)
        self.send_fails("alice", "ecdsa-sha2-nistp256", "can't receive encrypted messages")

    def test_v3_07_min_format_3_refuses_the_clear(self):
        self.write_cfg("bob", min_format=3)
        clear = self.put2("alice", "bob", "alice", body="en claro\n")
        self.set_format(3)
        enc = self.send("alice", "bob", "cifrado")
        ctx = self.context(self.hook("bob"))
        self.assertIn("cifrado", ctx)
        self.assertNotIn("en claro", ctx)
        st = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(st["m2:" + clear]["status"], "rejected")
        self.assertIn("format 2 is refused here (min_format 3)", st["m2:" + clear]["reason"])
        self.assertEqual(st["m2:" + enc]["status"], "accepted")
        rc, out = self.run_tty("bob", ["set", "min_format", "2"], "")
        self.assertIn("only goes up", out)

    def test_v3_08_locked_until_the_key_can_be_used_then_delivered(self):
        self.set_format(3)
        real = self.keys["bob"]
        self.write_cfg("bob", decrypt_key=str(self.tmp / "nowhere"), poll_seconds=0)
        mid = self.send("alice", "bob", "espera la clave")
        out = self.hook("bob")
        self.assertNotIn("espera la clave", json.dumps(out or {}))
        self.assertIn("encrypted message waits unread", (out or {}).get("systemMessage", ""))
        st = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(st["m2:" + mid]["status"], "locked")
        self.assertIsNone(self.hook("bob", HOOK_PROMPT))     # unchanged inputs: not checked again, not said again
        self.assertIn("NOT POSSIBLE HERE", self.cli("bob", "status").stdout)
        self.write_cfg("bob", decrypt_key=real)
        self.assertIn("espera la clave", self.context(self.hook("bob", HOOK_PROMPT)))

    def test_v3_09_without_age_messages_are_locked_not_rejected(self):
        self.set_format(3)
        mid = self.send("alice", "bob", "sin age")
        self.write_cfg("bob", poll_seconds=0)
        bindir = self.tmp / "noage"
        bindir.mkdir()
        for tool in ("git", "ssh-keygen", "ssh"):
            os.symlink(shutil.which(tool), str(bindir / tool))
        env = self.env("bob")
        env["PATH"] = str(bindir)
        p = subprocess.run([sys.executable, CLI, "hook"], input=HOOK_START.encode(), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotIn(b"sin age", p.stdout)
        self.assertIn(b"`age` is not installed", p.stdout, p.stderr)
        st = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(st["m2:" + mid]["status"], "locked")
        self.assertIn("sin age", self.context(self.hook("bob", HOOK_PROMPT)))

    def test_v3_10_carol_cannot_put_her_name_on_alices_ciphertext(self):
        self.set_format(3)
        mid = self.send("alice", "bob", "palabras de alice")
        md, _ = self.files_of(mid)
        self.write_cfg("bob", poll_seconds=0)
        self.assertIn("palabras de alice", self.context(self.hook("bob")))
        # carol copies the ciphertext into a message of her own, signed by her
        new = mid[:-1] + ("0" if mid[-1] != "0" else "1")
        forged = md.replace(b"from: alice", b"from: carol").replace(mid.encode(), new.encode())
        self.forge({"msg/bob/%s.md" % new: ("100644", forged),
                    "msg/bob/%s.sig" % new: ("100644", self.sign2(forged, "carol"))})
        out = self.hook("bob", HOOK_PROMPT)
        self.assertNotIn("palabras de alice", json.dumps(out or {}))
        st = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(st["m2:" + new]["status"], "rejected")
        self.assertIn("written for another message", st["m2:" + new]["reason"])

    def test_v3_11_reply_keeps_re_inside(self):
        self.set_format(3)
        first = self.send("bob", "alice", "pregunta")
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--re", first, input=b"respuesta\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        mid = p.stdout.split()[1]
        md, _ = self.files_of(mid)
        self.assertNotIn(first.encode(), md)
        self.assertIn('re="%s"' % first, self.context(self.hook("bob")))

    def test_v3_12_dry_run_shows_the_text_and_pushes_nothing(self):
        self.set_format(3)
        self.cli("alice", "status")
        self.send("alice", "bob", "para tener la punta")
        before = self.remote_tip()
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", "--dry-run", input=b"prueba seca\n")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("format 3", p.stdout)
        self.assertIn("[encrypted with age to bob's keys:]", p.stdout)
        self.assertIn("prueba seca", p.stdout)
        self.assertEqual(self.remote_tip(), before)

    def test_v3_13_too_long_once_encrypted(self):
        self.set_format(3)
        p = self.cli("alice", "send", "--to", "bob", "--level", "notify", input=("ñ€" * 3000 + "\n").encode())
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("too long once encrypted", p.stderr)

    def test_v3_14_a_0_6_reader_says_newer_and_shows_nothing(self):
        old = old_binary(self.tmp / "relevo-0.6.0", commit=RELEASE_060)
        if old is None:
            self.skipTest("no git history with the 0.6.0 binary")
        self.set_format(3)
        self.send("alice", "bob", "no para 0.6")
        p = subprocess.run([old, "hook"], input=HOOK_PROMPT.encode(), env=self.env("bob"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertNotIn(b"no para 0.6", p.stdout)
        self.assertIn(b"newer Relevo", p.stdout)

    def test_v3_16_a_revocation_seen_once_is_never_encrypted_to_again(self):
        self.set_format(3)
        with open(self.keys["bob"] + ".pub") as fh:
            t, b = fh.read().split()[:2]
        self.forge({".relevo/revoked_keys": ("100644", ("%s %s\n" % (t, b)).encode())})
        self.send_fails("alice", "no trusted key for bob")
        self.assertIn(b, (self.tmp / "alice" / "revoked_keys").read_text())   # kept locally
        self.forge({".relevo/revoked_keys": ("100644", b"")})                  # a writer deletes it
        self.send_fails("alice", "no trusted key for bob")

    def test_v3_17_an_unreadable_revocation_list_stops_encrypting(self):
        self.set_format(3)
        self.forge({".relevo/revoked_keys": ("100644", b"ssh-ed25519 not-base64!!\n")})
        self.send_fails("alice", "revoked_keys", "Nothing was sent")
        self.forge({".relevo/revoked_keys": ("100644", b"x" * 300000)})
        self.send_fails("alice", "revoked_keys", "Nothing was sent")

    def test_v3_18_a_damaged_key_file_locks_instead_of_rejecting(self):
        self.set_format(3)
        mid = self.send("alice", "bob", "con clave rota")
        good = self.keys["bob"]
        text = open(good).read().split("\n")
        body = "".join(text[1:-2])
        import base64
        raw = bytearray(base64.b64decode(body))
        raw[-1] ^= 0xff                      # the padding at the end of the private part
        broken = self.tmp / "bob-broken"
        broken.write_text(text[0] + "\n" + base64.b64encode(bytes(raw)).decode() + "\n" + text[-2] + "\n")
        broken.chmod(0o600)
        self.write_cfg("bob", decrypt_key=str(broken), poll_seconds=0)
        out = self.hook("bob")
        self.assertNotIn("con clave rota", json.dumps(out or {}))
        st = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(st["m2:" + mid]["status"], "locked")
        self.write_cfg("bob", decrypt_key=good)
        self.assertIn("con clave rota", self.context(self.hook("bob", HOOK_PROMPT)))

    def test_v3_15_status_and_set_decrypt_key(self):
        st = self.cli("bob", "status").stdout
        self.assertIn("reads 1, 2 and 3", st)
        self.assertRegex(st, r"decrypting: with \S*/keys/bob\n")
        rc, out = self.run_tty("bob", ["set", "decrypt_key", self.keys["bob"] + ".pub"], "")
        self.assertNotEqual(rc, 0, out)
        rc, out = self.run_tty("bob", ["set", "decrypt_key", self.keys["carol"]], "")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.cfg("bob")["decrypt_key"], self.keys["carol"])


@unittest.skipUnless(shutil.which("age"), "age is not installed")
class TestKeyKinds(unittest.TestCase):
    def test_v3_20_passphrase_keys_need_a_terminal(self):
        import tempfile
        from pathlib import Path
        relevo = load_module()
        with tempfile.TemporaryDirectory() as d:
            k = Path(d) / "k"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "secreto", "-f", str(k)], check=True)
            self.assertEqual(relevo.private_key_kind(k.read_bytes()), ("ssh-ed25519", True))
            k2 = Path(d) / "k2"
            subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(k2)], check=True)
            self.assertEqual(relevo.private_key_kind(k2.read_bytes()), ("ssh-ed25519", False))
            self.assertIsNone(relevo.private_key_kind((Path(d) / "k2.pub").read_bytes()))

            class C(dict):
                pass
            cfg = C(signing_key=str(k))
            ident = relevo.decrypt_identity(cfg)
            self.assertIn("passphrase", ident["problem"])
            relevo.DECRYPT_TTY = True
            try:
                ident2 = relevo.decrypt_identity(cfg)
            finally:
                relevo.DECRYPT_TTY = False
            self.assertIsNone(ident2["problem"])
            self.assertNotEqual(ident["setup"], ident2["setup"])
            self.assertIn("key::", relevo.decrypt_identity(C(signing_key="key::ssh-ed25519 AAAA"))["problem"])


class TestSealedOrder(unittest.TestCase):
    def test_v3_21_layout_then_binding_then_level(self):
        relevo = load_module()
        head = {"mailbox": MAILBOX_ID, "from": "alice", "to": "bob", "id": "20261209T110000Z-a1b2c3d40000000c"}
        good = "relevo: 3\nmailbox: %s\nfrom: alice\nto: bob\nid: %s\n" % (MAILBOX_ID, head["id"])

        def reason(text):
            try:
                relevo.parse_sealed(text.encode(), dict(head))
            except relevo.Reject as r:
                return r.reason
            return "accepted"
        self.assertIn("malformed", reason(good + "level: act\nno separator\n"))
        self.assertIn("malformed", reason(good.replace("from: alice", "from: carol") + "level: notify\nhola\n"))
        self.assertIn("another message", reason(good.replace("relevo: 3", "relevo: 4") + "level: notify\n---\nx\n"))
        self.assertIn("another message", reason(good.replace("from: alice", "from: carol") + "level: act\n---\nx\n"))
        self.assertIn("level is not allowed", reason(good + "level: act\n---\nx\n"))
        self.assertIn("malformed", reason(good + "level: notify\r\n---\nx\n"))
        self.assertEqual(reason(good + "level: notify\n---\nx\n"), "accepted")


if __name__ == "__main__":
    unittest.main()
