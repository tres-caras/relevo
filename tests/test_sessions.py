"""Replies go back to the session that asked (docs/sessions.md).

Alice works in two Claude Code sessions, S1 (folder `billing`) and S2 (folder `web`). She
asks Bob something from S1; Bob answers with `--re`. The answer shows in S1, not in S2,
while S1 may still be open; elsewhere the person is told where it waits.
"""
import json
import os
import re
import subprocess
import unittest

from test_relevo import CLI
from v2world import MAILBOX_ID, World2, message2


def hook_input(event, sid, cwd):
    d = {"hook_event_name": event, "session_id": sid, "cwd": cwd}
    if event == "SessionStart":
        d["source"] = "startup"
    if event == "UserPromptSubmit":
        d["prompt"] = "hi"
    return json.dumps(d)


class Sessions(World2):
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 2\n" % MAILBOX_ID).encode()

    def setUp(self):
        super().setUp()
        cfg = self.tmp / "alice" / "config.json"   # every prompt fetches: no 60 s throttle in a test
        d = json.loads(cfg.read_text())
        d["poll_seconds"] = 0
        cfg.write_text(json.dumps(d))

    def run_in(self, person, args, sid=None, cwd=None, input=b"", extra=None):
        env = self.env(person)
        env.pop("CLAUDE_CODE_SESSION_ID", None)
        env.pop("RELEVO_SESSION", None)
        if sid:
            env["CLAUDE_CODE_SESSION_ID"] = sid
        env.update(extra or {})
        folder = self.tmp / (cwd or "plain")
        folder.mkdir(exist_ok=True)
        p = subprocess.run([CLI] + list(args), input=input, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, cwd=str(folder))
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def hook_in(self, person, sid, cwd, event="SessionStart"):
        rc, out, err = self.run_in(person, ["hook"], input=hook_input(event, sid, str(self.tmp / cwd)).encode())
        self.assertEqual(rc, 0, err)
        return json.loads(out) if out.strip() else None

    def sent_id(self, out):
        return re.search(r"sent (\S+)", out).group(1)

    def ask_and_answer(self, answer="the answer is 42\n"):
        """alice (session S1, folder billing) asks bob; bob answers with --re."""
        self.hook_in("alice", "S1", "billing")
        self.hook_in("alice", "S2", "web")
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=b"what is the answer?\n")
        self.assertEqual(rc, 0, err)
        asked = self.sent_id(out)
        self.assertIn("what is the answer?", self.context(self.hook("bob")))
        rc, out, err = self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked],
                                   input=answer.encode())
        self.assertEqual(rc, 0, err)
        return asked, self.sent_id(out)

    def test_s01_the_reply_waits_for_the_session_that_asked(self):
        asked, reply = self.ask_and_answer()
        other = self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        self.assertNotIn("the answer is 42", json.dumps(other))
        self.assertIn("waiting for the session that asked (folder billing)", other["systemMessage"])
        again = self.hook_in("alice", "S2", "web", "UserPromptSubmit")    # told once, not on every prompt
        self.assertNotIn("waiting for the session", json.dumps(again))
        mine = self.hook_in("alice", "S1", "billing", "UserPromptSubmit")
        ctx = self.context(mine)
        self.assertIn("the answer is 42", ctx)
        self.assertIn('re="%s"' % asked, ctx)
        self.assertIn("(It answers your message %s to bob, sent from this session.)" % asked, ctx)
        self.assertIn("a reply to what this session sent", mine["systemMessage"])
        self.assertNotIn("the answer is 42", json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s02_once_that_session_ends_any_session_shows_it(self):
        asked, reply = self.ask_and_answer()
        self.assertNotIn("the answer is 42", json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))
        self.hook_in("alice", "S1", "billing", "SessionEnd")
        ctx = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("the answer is 42", ctx)
        self.assertIn("sent from another session, in the folder billing", ctx)

    def test_s03_the_hold_ends_after_a_while(self):
        asked, reply = self.ask_and_answer()
        self.assertNotIn("the answer is 42", json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        for k in state["routing"]:
            state["routing"][k] -= 1801            # it has waited longer than HOLD_MAX
        st.write_text(json.dumps(state))
        self.assertIn("the answer is 42", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s04_a_stale_session_does_not_hold(self):
        asked, reply = self.ask_and_answer()
        sent = self.tmp / "alice" / "sent.json"
        d = json.loads(sent.read_text())
        d[asked]["at"] -= 7201
        sent.write_text(json.dumps(d))
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        state["sessions"]["S1"]["at"] -= 7201       # S1 not seen for more than SESSION_FRESH
        st.write_text(json.dumps(state))
        self.assertIn("the answer is 42", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s05_inbox_shows_everything_with_where_it_belongs(self):
        asked, reply = self.ask_and_answer()
        rc, out, err = self.run_in("alice", ["inbox"], sid="S2", cwd="web")
        self.assertIn("the answer is 42", out)
        self.assertIn("sent from another session, in the folder billing", out)
        rc, out, err = self.run_in("alice", ["inbox", "--json"], sid="S2", cwd="web")
        self.assertEqual(json.loads(out)["messages"], [])   # read once, by the person

    def test_s06_messages_without_re_go_anywhere_as_before(self):
        self.hook_in("alice", "S1", "billing")
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=b"q\n")
        self.hook("bob")
        rc, out, err = self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"no re here\n")
        self.assertIn("no re here", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s07_re_only_counts_for_a_reply_from_the_person_asked(self):
        # alice asked bob; carol answers pointing at that id: shown anywhere, no note
        self.hook_in("alice", "S1", "billing")
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=b"for bob\n")
        asked = self.sent_id(out)
        rc, out, err = self.run_in("carol", ["send", "--to", "alice", "--level", "notify", "--re", asked],
                                   input=b"carol butts in\n")
        self.assertEqual(rc, 0, err)
        ctx = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("carol butts in", ctx)
        self.assertNotIn("It answers", ctx)

    def test_s08_the_mcp_session_id_counts_too(self):
        self.hook_in("alice", "S2", "web")
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], cwd="billing",
                                   input=b"from codex\n", extra={"RELEVO_SESSION": "mcp-abc123"})
        asked = self.sent_id(out)
        self.assertEqual(json.loads((self.tmp / "alice" / "sent.json").read_text())[asked]["session"], "mcp-abc123")
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked], input=b"to codex\n")
        self.assertNotIn("to codex", json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))
        rc, out, err = self.run_in("alice", ["inbox"], cwd="billing", extra={"RELEVO_SESSION": "mcp-abc123"})
        self.assertIn("to codex", out)
        self.assertIn("sent from this session", out)

    def test_s09_bad_re_is_refused_and_format_1_drops_it(self):
        rc, out, err = self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", "../x"], input=b"x\n")
        self.assertNotEqual(rc, 0)
        self.assertIn("--re must be", err)

    def test_s10_a_terminal_send_is_not_held(self):
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], input=b"from a terminal\n")
        asked = self.sent_id(out)
        self.assertIsNone(json.loads((self.tmp / "alice" / "sent.json").read_text())[asked]["session"])
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked], input=b"back to you\n")
        ctx = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("back to you", ctx)
        self.assertIn("sent from a terminal, in the folder plain", ctx)


class SessionsFormat1(World2):
    def test_s11_format_1_sends_without_re(self):
        p = subprocess.run([CLI, "send", "--to", "alice", "--level", "notify", "--re",
                            "20261209T161523Z-0ef6662afa9bf756"], input=b"x\n", stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=self.env("bob"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b"format 1 can't say which message this answers", p.stderr)


class ReParsing(World2):
    MAILBOX_FILE = ("relevo-mailbox: 2\nid: %s\nformat: 2\n" % MAILBOX_ID).encode()

    def test_s12_the_re_line_is_strict(self):
        good = "20261209T161523Z-0ef6662afa9bf756"
        ok = self.put2("alice", "bob", "alice", body="fine\n", extra_head="re: %s\n" % good)
        bad1 = self.put2("alice", "bob", "alice", body="bad1\n", extra_head="re: nope\n")
        bad2 = self.put2("alice", "bob", "alice", body="bad2\n", extra_head="re: %s\nre: %s\n" % (good, good))
        ctx = self.context(self.hook("bob"))
        self.assertIn("fine", ctx)
        self.assertIn('re="%s"' % good, ctx)
        self.assertNotIn("bad1", ctx)
        self.assertNotIn("bad2", ctx)
        log = self.log("bob")
        self.assertIn("%s (v2)" % ok, log)
        self.assertEqual(log.count("unknown or misplaced header line"), 2, log)


if __name__ == "__main__":
    unittest.main()
