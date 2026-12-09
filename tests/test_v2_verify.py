"""Negative verification tests for the v2 receive path."""

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_relevo import new_id
from v2world import OTHER_ID, World2, message2


class TestV2Verification(World2):
    def marker(self, suffix=""):
        return "BODY_MARKER_" + self._testMethodName + suffix

    def assert_hidden(self, out, marker):
        self.assertNotIn(marker, json.dumps(out, ensure_ascii=False))

    def assert_logged(self, mid, status, reason=None, version=2):
        label = mid + (" (v2)" if version == 2 else "")
        rows = [line for line in self.log("bob").splitlines()
                if label + "  from " in line]
        self.assertEqual(len(rows), 1, self.log("bob"))
        self.assertEqual(rows[0].split()[1], status, rows[0])
        if reason is not None:
            self.assertIn(reason, rows[0])
        return rows[0]

    def assert_blocked(self, mid, marker, reason=None, status="rejected"):
        out = self.hook("bob")
        self.assert_hidden(out, marker)
        self.assert_logged(mid, status, reason)
        return out

    def reject2(self, reason, **kwargs):
        marker = self.marker()
        mid = self.put2("alice", "bob", "alice", body=marker, **kwargs)
        self.assert_blocked(mid, marker, reason)

    def forge_pair(self, mid, data, key_of="alice", sig=None):
        if sig is None:
            sig = self.sign2(data, key_of)
        base = "msg/bob/" + mid
        self.forge({
            base + ".md": ("100644", data),
            base + ".sig": ("100644", sig),
        })

    def test_missing_signature(self):
        self.reject2("no signature file", no_sig=True)

    def test_signature_symlink(self):
        self.reject2(
            "signature is not a regular file (mode 120000)",
            sig_mode="120000", sig=b"../../alice/signature",
        )

    def test_executable_message(self):
        self.reject2("not a regular file (mode 100755)", md_mode="100755")

    def test_tampered_message(self):
        marker = self.marker()
        mid, original = message2("alice", "bob", body="original bytes")
        signature = self.sign2(original, "alice")
        tampered = original.replace(b"original bytes", marker.encode())
        self.forge_pair(mid, tampered, sig=signature)
        self.assert_blocked(mid, marker, "bad signature")

    def test_git_signature_namespace(self):
        self.reject2("bad signature", namespace="git")

    def test_unknown_signer_is_held(self):
        marker = self.marker()
        mid = self.put2("mallory", "bob", "mallory", body=marker)
        reason = "signed by a key you have not trusted"
        self.assert_blocked(mid, marker, reason, status="held")
        self.assert_blocked(mid, marker, reason, status="held")

    def test_from_is_not_signer(self):
        marker = self.marker()
        mid = self.put2("alice", "bob", "bob", body=marker)
        self.assert_blocked(
            mid, marker, "'from' (alice) is not the signer (bob)"
        )

    def test_revoked_signer(self):
        marker = self.marker()
        mid = self.put2("alice", "bob", "alice", body=marker)
        key = Path(self.keys["alice"] + ".pub").read_text().split()
        self.forge({
            ".relevo/revoked_keys": (
                "100644", ("%s %s\n" % (key[0], key[1])).encode()
            ),
        })
        self.assert_blocked(mid, marker, "signing key is revoked")

    def test_other_mailbox(self):
        self.reject2("signed for another mailbox", mailbox=OTHER_ID)

    def test_wrong_recipient_path(self):
        marker = self.marker()
        mid = self.put2("alice", "carol", "alice", folder="bob", body=marker)
        self.assert_blocked(mid, marker, "'to' is carol, not you")

    def test_filename_does_not_match_id(self):
        marker = self.marker()
        mid, name = new_id(), new_id()
        self.assertNotEqual(mid, name)
        self.put2("alice", "bob", "alice", mid=mid, name=name, body=marker)
        self.assert_blocked(name, marker, "id does not match the file name")

    def test_unknown_header(self):
        self.reject2("unknown or misplaced header line", extra_head="color: red\n")

    def test_envelope_wrong_order(self):
        marker = self.marker()
        mid, data = message2("alice", "bob", body=marker)
        lines = data.split(b"\n")
        lines[1], lines[2] = lines[2], lines[1]
        self.forge_pair(mid, b"\n".join(lines))
        self.assert_blocked(mid, marker, "malformed envelope (mailbox)")

    def test_act_level(self):
        self.reject2("level is not allowed (only notify, suggest)", level="act")

    def test_version_one_under_msg(self):
        self.reject2("format 1 is not allowed under msg/", version=1)

    def test_frontmatter_first_line_under_msg(self):
        marker = self.marker()
        mid, data = message2("alice", "bob", body=marker)
        data = b"---\n" + data.split(b"\n", 1)[1]
        self.forge_pair(mid, data)
        self.assert_blocked(mid, marker, "first line is not `relevo: <version>`")

    def test_created_in_future(self):
        created = datetime.now(timezone.utc) + timedelta(days=1)
        self.reject2("created in the future", created=created)

    def test_expiry_exceeds_thirty_days(self):
        created = datetime.now(timezone.utc) - timedelta(hours=1)
        self.reject2(
            "expires must be after created and within 30 days",
            created=created, expires=created + timedelta(days=31),
        )

    def test_expired_message(self):
        marker = self.marker()
        now = datetime.now(timezone.utc)
        mid = self.put2(
            "alice", "bob", "alice", body=marker,
            created=now - timedelta(days=2),
            expires=now - timedelta(days=1),
        )
        self.assert_blocked(mid, marker, "expired ", status="expired")
        self.assert_blocked(mid, marker, "expired ", status="expired")

    def test_oversize_message(self):
        marker = self.marker()
        mid, data = message2("alice", "bob", body=marker + "\n" + "x" * 16385)
        self.assertGreater(len(data), 16384)
        self.forge_pair(mid, data)
        self.assert_blocked(mid, marker, "file larger than 16384 bytes")

    def test_oversize_signature(self):
        marker = self.marker()
        mid, data = message2("alice", "bob", body=marker)
        signature = self.sign2(data, "alice")
        signature += b"\n" * (8193 - len(signature))
        self.assertGreater(len(signature), 8192)
        self.forge_pair(mid, data, sig=signature)
        self.assert_blocked(mid, marker, "signature larger than 8192 bytes")

    def test_no_mailbox_pin_skips_v2_but_delivers_v1(self):
        config_path = self.tmp / "bob" / "config.json"
        config = json.loads(config_path.read_text())
        del config["mailbox_id"]
        config_path.write_text(json.dumps(config))

        marker = self.marker("_v2")
        mid2 = self.put2("alice", "bob", "alice", body=marker)
        legacy = self.marker("_legacy")
        mid1 = self.put("alice", "bob", "alice", body=legacy)

        out = self.hook("bob")
        self.assert_hidden(out, marker)
        self.assertIn(legacy, self.context(out))
        self.assertNotIn(mid2, self.log("bob"))
        self.assert_logged(mid1, "accepted", version=1)
        self.assert_hidden(self.hook("bob"), marker)
        self.assertNotIn(mid2, self.log("bob"))

    def test_min_format_two_rejects_v1_and_delivers_v2(self):
        config_path = self.tmp / "bob" / "config.json"
        config = json.loads(config_path.read_text())
        config["min_format"] = 2
        config_path.write_text(json.dumps(config))

        legacy = self.marker("_legacy")
        mid1 = self.put("alice", "bob", "alice", body=legacy)
        marker = self.marker("_v2")
        mid2 = self.put2("alice", "bob", "alice", body=marker)

        out = self.hook("bob")
        self.assert_hidden(out, legacy)
        self.assertIn(marker, self.context(out))
        self.assert_logged(
            mid1, "rejected", "format 1 is refused here (min_format 2)", version=1
        )
        self.assert_logged(mid2, "accepted")

    def test_newer_version_is_not_delivered(self):
        marker = self.marker()
        mid = self.put2("alice", "bob", "alice", version=3, body=marker)
        out = self.assert_blocked(
            mid, marker, "format 3 needs a newer Relevo", status="newer"
        )
        self.assertIn("need a newer Relevo", (out or {}).get("systemMessage", ""))
        self.assert_blocked(mid, marker, status="newer")

    def test_newer_version_for_other_mailbox_has_no_update_notice(self):
        marker = self.marker()
        mid = self.put2(
            "alice", "bob", "alice", version=3, mailbox=OTHER_ID, body=marker
        )
        out = self.assert_blocked(mid, marker, "signed for another mailbox")
        self.assertNotIn(
            "need a newer Relevo", (out or {}).get("systemMessage", "")
        )

    def test_decisions_follow_signature_inputs(self):
        marker = self.marker()
        mid, data = message2("alice", "bob", body=marker)
        bad_signature = self.sign2(data + b"\ntampered", "alice")
        self.forge_pair(mid, data, sig=bad_signature)
        self.assert_blocked(mid, marker, "bad signature")

        self.forge({
            "msg/bob/%s.sig" % mid: ("100644", self.sign2(data, "alice")),
        })
        out = self.hook("bob")
        self.assertIn(marker, self.context(out))
        self.assert_logged(mid, "accepted")
        self.assert_hidden(self.hook("bob"), marker)

    def test_read_is_final_after_resigning_same_id(self):
        original = self.marker("_original")
        mid = self.put2("alice", "bob", "alice", body=original)
        self.assertIn(original, self.context(self.hook("bob")))
        before = self.assert_logged(mid, "accepted")

        replacement = self.marker("_replacement")
        _, data = message2("alice", "bob", mid=mid, body=replacement)
        self.forge_pair(mid, data)
        for _ in range(2):
            out = self.hook("bob")
            self.assert_hidden(out, replacement)
            self.assert_hidden(out, original)
            self.assertEqual(self.assert_logged(mid, "accepted"), before)


if __name__ == "__main__":
    unittest.main()
