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
        self.assertIn('a message from bob that says it answers what you asked from billing at ', other["systemMessage"])
        self.assertIn('("what is the answer?"): waiting there', other["systemMessage"])
        again = self.hook_in("alice", "S2", "web", "UserPromptSubmit")    # told once, not on every prompt
        self.assertNotIn("waiting there", json.dumps(again))
        mine = self.hook_in("alice", "S1", "billing", "UserPromptSubmit")
        ctx = self.context(mine)
        self.assertIn("the answer is 42", ctx)
        self.assertIn('re="%s"' % asked, ctx)
        self.assertRegex(ctx, r"\(bob says this answers your message %s, which you sent from this session at "
                              r"\d\d:\d\d\.\)" % asked)
        self.assertNotIn("what is the answer?", ctx)   # the person's words go to the person only
        self.assertIn("marked as a reply to what this session sent", mine["systemMessage"])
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
        self.assertNotIn("says this answers", ctx)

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


    # ---- after the review of 0.5 (docs/sessions.md)

    def test_s13_a_reply_that_would_expire_while_waiting_is_not_held(self):
        from datetime import datetime, timedelta, timezone
        self.hook_in("alice", "S1", "billing")
        self.hook_in("alice", "S2", "web")
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=b"quick?\n")
        asked = self.sent_id(out)
        self.put2("bob", "alice", "bob", body="short-lived answer\n", extra_head="re: %s\n" % asked,
                  expires=datetime.now(timezone.utc) + timedelta(minutes=20))
        self.assertIn("short-lived answer", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s14_replies_held_for_others_do_not_crowd_out_the_one_for_this_session(self):
        self.hook_in("alice", "S1", "billing")
        self.hook_in("alice", "S2", "web")
        for i in range(6):   # six questions from S1, answered: all held for S1
            rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1",
                                       cwd="billing", input=b"q%d\n" % i)
            self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", self.sent_id(out)],
                        input=b"for S1 number %d\n" % i)
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S2", cwd="web",
                                   input=b"from web\n")
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", self.sent_id(out)],
                    input=b"for S2\n")
        got = ""
        for _ in range(3):
            got += json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("for S2", got)
        self.assertNotIn("for S1 number", got)
        state = json.loads((self.tmp / "alice" / "state.json").read_text())
        self.assertEqual(state.get("for_inbox"), [])   # nothing pushed aside for /relevo:inbox
        got = ""
        for _ in range(3):
            got += json.dumps(self.hook_in("alice", "S1", "billing", "UserPromptSubmit"))
        self.assertEqual(sorted(set(re.findall(r"for S1 number \d", got))),
                         ["for S1 number %d" % i for i in range(6)])

    def test_s15_the_session_that_asked_gets_it_inside_the_poll_window(self):
        cfg = self.tmp / "alice" / "config.json"
        d = json.loads(cfg.read_text())
        d["poll_seconds"] = 3600
        cfg.write_text(json.dumps(d))
        asked, reply = self.ask_and_answer()
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        state["last_attempt"] = 0    # S2's prompt fetches; S1's next prompt is inside the window
        st.write_text(json.dumps(state))
        other = self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        self.assertNotIn("the answer is 42", json.dumps(other))
        self.assertIn("waiting there", other["systemMessage"])   # it did fetch, and held it
        self.assertIn("the answer is 42", self.context(self.hook_in("alice", "S1", "billing", "UserPromptSubmit")))

    def test_s16_notice_delivery_holds_the_same_way(self):
        cfg = self.tmp / "alice" / "config.json"
        d = json.loads(cfg.read_text())
        d["delivery"] = "notice"
        cfg.write_text(json.dumps(d))
        asked, reply = self.ask_and_answer()
        other = json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertNotIn(reply, other)
        self.assertIn("waiting there", other)
        mine = self.context(self.hook_in("alice", "S1", "billing", "UserPromptSubmit"))
        self.assertIn('id="%s"' % reply, mine)
        self.assertNotIn("the answer is 42", mine)   # notice: the text waits for /relevo:inbox

    def test_s17_a_damaged_sent_record_never_stops_delivery(self):
        asked, reply = self.ask_and_answer()
        sent = self.tmp / "alice" / "sent.json"
        d = json.loads(sent.read_text())
        d[asked]["at"] = "yesterday"
        sent.write_text(json.dumps(d))
        self.assertIn("the answer is 42", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))
        d[asked]["at"] = 10 ** 30                     # an int, but no time a computer can print
        sent.write_text(json.dumps(d))
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked], input=b"and again\n")
        self.assertIn("and again", self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))
        rc, out, err = self.run_in("alice", ["inbox"], sid="S2", cwd="web")
        self.assertEqual(rc, 0, err)

    def test_s18_session_end_waits_briefly_for_the_lock(self):
        import fcntl
        import threading
        asked, reply = self.ask_and_answer()
        fh = open(str(self.tmp / "alice" / "state.lock"), "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        threading.Timer(1.0, fh.close).start()   # another hook, done in a second
        self.hook_in("alice", "S1", "billing", "SessionEnd")
        state = json.loads((self.tmp / "alice" / "state.json").read_text())
        self.assertTrue(state["sessions"]["S1"].get("ended"))

    def test_s19_two_long_replies_stay_within_the_context_limit(self):
        self.hook_in("alice", "S1", "billing")
        ids = []
        for body in (b"A" * 7000 + b"\n", b"B" * 399 + b"\n"):   # an estimate of 8000 exactly
            rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1",
                                       cwd="billing", input=b"q\n")
            self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", self.sent_id(out)], input=body)
        first = self.context(self.hook_in("alice", "S1", "billing", "UserPromptSubmit"))
        second = self.context(self.hook_in("alice", "S1", "billing", "UserPromptSubmit"))
        for ctx in (first, second):   # never both at once; one long block alone may pass by its notes
            self.assertEqual(("AAAA" in ctx) + ("BBBB" in ctx), 1, ctx[:200])
            self.assertLessEqual(len(ctx), 8000 if "BBBB" in ctx else 8300)
        self.assertIn("AAAA", first + second)       # and both do arrive
        self.assertIn("BBBB", first + second)

    def test_s20_the_hold_is_not_restarted_and_the_person_is_told_once(self):
        asked, reply = self.ask_and_answer()
        self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        first = dict(state["routing"])
        self.assertEqual(state["told_by_session"], dict((k, ["S2"]) for k in first))
        state["backlog"] = False
        state["last_attempt"] = 0
        st.write_text(json.dumps(state))
        later = self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        state = json.loads(st.read_text())
        self.assertEqual(state["routing"], first)       # same start: the 30 minutes don't begin again
        self.assertNotIn("waiting there", json.dumps(later))
        self.assertEqual(state["told_by_session"], dict((k, ["S2"]) for k in first))   # still known while it waits
        self.assertNotIn("waiting there", json.dumps(self.hook_in("alice", "S2", "web", "UserPromptSubmit")))

    def test_s21_over_the_cap_open_sessions_go_before_end_markers(self):
        from test_relevo import load_module
        mod = load_module()
        state = {}
        mod.touch_session(state, "S1", "billing", 1000, ended=True)
        for i in range(mod.SESSIONS_CAP + 5):
            mod.touch_session(state, "open%d" % i, "web", 2000 + i)
        self.assertEqual(len(state["sessions"]), mod.SESSIONS_CAP)
        self.assertTrue(state["sessions"]["S1"]["ended"])

    def test_s22_a_failed_send_leaves_no_record(self):
        hook = self.remote / "hooks" / "pre-receive"   # the mailbox refuses every push
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=b"lost\n")
        self.assertNotEqual(rc, 0)
        sent = self.tmp / "alice" / "sent.json"
        self.assertEqual(json.loads(sent.read_text()) if sent.exists() else {}, {})

    def test_s24_a_push_whose_outcome_is_unknown_keeps_its_record(self):
        import contextlib
        import io
        from unittest import mock
        from test_relevo import load_module
        mod = load_module()
        env = self.env("alice")
        env["CLAUDE_CODE_SESSION_ID"] = "S1"
        err = mod.Fail("could not push; Relevo could not check whether the last attempt went through")
        err.outcome_unknown = True
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(mod, "publish", side_effect=err), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(mod.Fail):
                mod.send_message(mod.Cfg().load(), "bob", "notify", b"maybe sent\n")
        records = json.loads((self.tmp / "alice" / "sent.json").read_text())
        self.assertEqual([v["session"] for v in records.values()], ["S1"])   # a reply may still come

    def test_s25_old_session_entries_are_dropped(self):
        from test_relevo import load_module
        mod = load_module()
        state = {}
        mod.touch_session(state, "old", "billing", 1000, ended=True)
        mod.touch_session(state, "new", "web", 1000 + mod.SESSION_FRESH)
        self.assertEqual(sorted(state["sessions"]), ["new"])

    # ---- 0.6: every session the person uses says so, to them and to Claude

    def test_s26_every_session_tells_once_and_claude_hears_it_without_the_text(self):
        self.hook_in("alice", "S3", "docs")   # open before the reply arrives
        asked, reply = self.ask_and_answer()
        for sid, folder in (("S2", "web"), ("S3", "docs")):
            out = self.hook_in("alice", sid, folder, "UserPromptSubmit")
            self.assertIn("waiting there", out["systemMessage"])
            self.assertIn('a message from bob that says it answers what you asked from billing at ',
                          out["systemMessage"])
            self.assertIn('("what is the answer?")', out["systemMessage"])   # the person recognises it
            ctx = self.context(out)
            self.assertIn("verified reply is waiting for another of your user's sessions", ctx)
            self.assertIn("from bob, which says it answers what your user asked from the session in the folder "
                          "billing at ", ctx)
            self.assertNotIn("what is the answer?", ctx)   # own words may quote someone: not for the model
            self.assertIn("ask whether they want to read it here (/relevo:inbox)", ctx)
            self.assertNotIn("the answer is 42", json.dumps(out))
            self.assertIsNone(self.hook_in("alice", sid, folder, "UserPromptSubmit"))   # once per session
        self.assertIn("the answer is 42", self.context(self.hook_in("alice", "S1", "billing", "UserPromptSubmit")))

    def test_s27_the_first_words_are_short_and_clean(self):
        self.hook_in("alice", "S1", "billing")
        body = "hola\u202e  \x1b[31mrojo\x1b[0m\n\n" + "palabra " * 20
        rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1", cwd="billing",
                                   input=body.encode())
        self.assertEqual(rc, 0, err)
        what = json.loads((self.tmp / "alice" / "sent.json").read_text())[self.sent_id(out)]["what"]
        self.assertTrue(what.startswith("hola [31mrojo[0m palabra"), what)
        self.assertLessEqual(len(what), 61)
        self.assertTrue(what.endswith("…"))
        self.assertNotRegex(what, "[\x00-\x1f\u202e]")

    def test_s28_state_from_0_5_still_works(self):
        asked, reply = self.ask_and_answer()
        sent = self.tmp / "alice" / "sent.json"
        d = json.loads(sent.read_text())
        del d[asked]["what"]                          # a record written by 0.5
        sent.write_text(json.dumps(d))
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        state["routing"] = {"m2:" + reply: int(state["sessions"]["S1"]["at"]) - 60}   # held by 0.5
        state["routing_told"] = ["m2:" + reply]      # 0.5 kept one list for every session
        st.write_text(json.dumps(state))
        out = self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        self.assertIn("waiting there", out["systemMessage"])
        self.assertNotIn("the answer is 42", json.dumps(out))
        state = json.loads(st.read_text())
        self.assertEqual(state["routing"], {"m2:" + reply: int(state["sessions"]["S1"]["at"]) - 60})   # same hold
        self.assertEqual(state["routing_told"], ["m2:" + reply])   # 0.5's own key is left as it was

    def test_s29_with_no_room_beside_a_long_message_the_note_goes_first(self):
        asked, reply = self.ask_and_answer()
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"L" * 7000 + b"\n")
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"M" * 7000 + b"\n")
        first = self.hook_in("alice", "S2", "web", "UserPromptSubmit")   # the note first, whatever waits
        ctx = self.context(first)
        self.assertIn("waiting for another of your user's sessions", ctx)
        self.assertIn("waiting there", first["systemMessage"])
        self.assertNotIn("LLLL", ctx)
        self.assertNotIn("MMMM", ctx)
        self.assertIn("2 more messages waiting", first["systemMessage"])
        got = ""
        for _ in range(2):   # then the long ones, one per prompt, each within the limit
            ctx = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
            self.assertLessEqual(len(ctx), 8000)
            self.assertNotIn("waiting for another", ctx)
            got += ctx
        self.assertIn("LLLL", got)
        self.assertIn("MMMM", got)

    def test_s31_a_long_message_waits_for_a_note_only_once_and_never_into_the_inbox(self):
        import time
        self.hook_in("alice", "S3", "docs")
        self.hook_in("alice", "S4", "notes")
        asked, reply = self.ask_and_answer()
        self.hook_in("alice", "S2", "web", "UserPromptSubmit")   # S2 holds it: an active hold
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"L" * 7000 + b"\n")
        time.sleep(1.1)   # ids are per second: the long one is the oldest
        for i in range(6):
            self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"short %d\n" % i)
        first = self.context(self.hook_in("alice", "S3", "docs", "UserPromptSubmit"))
        self.assertIn("LLLL", first)                  # more than 5 wait: the long one is not sent away
        self.assertNotIn("waiting for another of your user's sessions", first)
        self.assertIn("waiting for another of your user's sessions",
                      self.context(self.hook_in("alice", "S3", "docs", "UserPromptSubmit")))

    def test_s32_a_new_note_does_not_hold_back_the_same_message_twice(self):
        self.hook_in("alice", "S1", "billing")
        self.hook_in("alice", "S2", "web")
        asked = []
        for q in (b"q1\n", b"q2\n"):
            rc, out, err = self.run_in("alice", ["send", "--to", "bob", "--level", "notify"], sid="S1",
                                       cwd="billing", input=q)
            asked.append(self.sent_id(out))
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked[0]], input=b"a1\n")
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify"], input=b"L" * 7000 + b"\n")
        first = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("waiting for another of your user's sessions", first)
        self.assertNotIn("LLLL", first)               # waited once, for the note
        self.run_in("bob", ["send", "--to", "alice", "--level", "notify", "--re", asked[1]], input=b"a2\n")
        second = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("LLLL", second)                 # not twice: the new note waits instead
        self.assertNotIn("waiting for another of your user's sessions", second)
        third = self.context(self.hook_in("alice", "S2", "web", "UserPromptSubmit"))
        self.assertIn("waiting for another of your user's sessions", third)

    def test_s30_a_reply_stops_being_announced_after_the_cap(self):
        asked, reply = self.ask_and_answer()
        st = self.tmp / "alice" / "state.json"
        self.hook_in("alice", "S2", "web", "UserPromptSubmit")
        state = json.loads(st.read_text())
        state["told_by_session"]["m2:" + reply] = ["X%d" % i for i in range(200)]
        st.write_text(json.dumps(state))
        self.assertIsNone(self.hook_in("alice", "S9", "other", "UserPromptSubmit"))

    def test_s23_a_hold_for_a_message_gone_from_the_mailbox_is_forgotten(self):
        self.hook_in("alice", "S1", "billing")
        st = self.tmp / "alice" / "state.json"
        state = json.loads(st.read_text())
        state["routing"] = {"m2:20261209T000000Z-0000000000000000": int(state["sessions"]["S1"]["at"])}
        state["told_by_session"] = {"m2:20261209T000000Z-0000000000000000": ["S2"]}
        st.write_text(json.dumps(state))
        self.hook_in("alice", "S1", "billing", "UserPromptSubmit")
        state = json.loads(st.read_text())
        self.assertEqual(state["routing"], {})
        self.assertEqual(state["told_by_session"], {})


class SessionsFormat1(World2):
    def test_s11_format_1_sends_without_re(self):
        p = subprocess.run([CLI, "send", "--to", "alice", "--level", "notify", "--re",
                            "20261209T161523Z-0ef6662afa9bf756"], input=b"x\n", stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=self.env("bob"))
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn(b"format 1 can't say which message this answers", p.stderr)
        sent = re.search(rb"sent (\S+)", p.stdout).group(1).decode()
        files = self.git(self.remote, "ls-tree", "-r", "--name-only", "main")
        path = [f for f in files.split() if sent in f][0]
        self.assertNotIn("re:", self.git(self.remote, "show", "main:" + path))   # on the wire, too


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
