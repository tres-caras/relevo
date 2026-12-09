"""Format v2 on the receiving side, the mailbox id, and the doorbell (format-v2.md).
Run: python3 -m unittest discover -s tests -v"""
import fcntl
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from test_relevo import CLI, HOOK_PROMPT, HOOK_START, load_module
from v2world import MAILBOX_ID, OTHER_ID, World2


class TestV2Basics(World2):
    def test_v2_01_a_signed_v2_message_is_delivered_once(self):
        mid = self.put2("alice", "bob", "alice", body="hola v2\n")
        out = self.hook("bob")
        self.assertIn("hola v2", self.context(out))
        self.assertIn('id="%s"' % mid, self.context(out))
        self.assertIsNone(self.hook("bob"))
        self.assertIn(mid + " (v2)", self.log("bob"))

    def test_v2_01b_show_rereads_a_read_v2_message(self):
        mid = self.put2("alice", "bob", "alice", body="read me twice v2\n")
        self.assertIn("read me twice v2", self.context(self.hook("bob")))   # read by a session
        self.assertIsNone(self.hook("bob"))
        out = self.cli("bob", "show", mid).stdout
        self.assertIn("read me twice v2", out)
        self.assertIn('from="alice"', out)
        self.assertIsNone(self.hook("bob"))                                  # still read: not shown again
        bad = self.put2("mallory", "bob", "mallory", body="held v2\n")
        self.hook("bob")
        self.assertNotIn("held v2", self.cli("bob", "show", bad).stdout)

    def test_v2_01c_a_failed_show_keeps_the_read_mark(self):
        mid = self.put2("alice", "bob", "alice", body="only once\n")
        self.assertIn("only once", self.context(self.hook("bob")))
        cur = self.git(self.remote, "show", "main:.relevo/allowed_signers") + "\n"
        kept = "".join(l + "\n" for l in cur.splitlines() if l.strip() and not l.startswith("alice "))
        self.forge({".relevo/allowed_signers": ("100644", kept.encode())}, msg="alice out for a while")
        self.assertNotIn("only once", self.cli("bob", "show", mid).stdout)
        self.forge({".relevo/allowed_signers": ("100644", cur.encode())}, msg="alice back")
        self.assertNotIn("only once", json.dumps(self.hook("bob")))
        self.assertIn("only once", self.cli("bob", "show", mid).stdout)

    def test_v2_02_the_same_id_in_both_folders_is_shown_once(self):
        from test_relevo import message
        mid, v1 = message("alice", "bob", body="uno\n")
        self.forge({"inbox/bob/%s.md" % mid: ("100644", v1)}, key=self.keys["alice"])
        self.put2("alice", "bob", "alice", mid=mid, body="dos\n")
        shown = json.dumps(self.hook("bob")) + json.dumps(self.hook("bob")) + json.dumps(self.hook("bob"))
        self.assertEqual(shown.count('id=\\"%s\\"' % mid), 1, shown)
        self.assertIn("already delivered", self.log("bob"))

    def test_v2_03_a_newer_record_is_dropped_once_it_expires(self):
        from datetime import datetime, timedelta, timezone
        now = datetime.now(timezone.utc)
        mid = self.put2("alice", "bob", "alice", version=3, body="futuro\n",
                        created=now - timedelta(minutes=1), expires=now + timedelta(seconds=3))
        self.assertIn("newer Relevo", self.hook("bob")["systemMessage"])
        time.sleep(4)
        out = self.hook("bob")
        self.assertNotIn("newer Relevo", json.dumps(out or {}))
        st = json.loads((self.tmp / "bob" / "state.json").read_text())
        self.assertEqual(st["seen"]["m2:" + mid]["status"], "expired")


GATE_SCRIPT = r"""
import importlib.machinery, importlib.util, sys, time
spec = importlib.util.spec_from_loader("m", importlib.machinery.SourceFileLoader("m", sys.argv[1]))
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
cfg = m.Cfg().load()
while time.time() < float(sys.argv[2]):
    time.sleep(0.001)
ok, t = m.gate_reserve(cfg, "ring")
print("RESERVED" if ok else "REFUSED")
"""


def file_changed(path, sid="s"):
    return json.dumps({"hook_event_name": "FileChanged", "session_id": sid, "cwd": "/",
                       "file_path": str(path), "event": "change"})


class TestDoorbell(World2):
    def setUp(self):
        World2.setUp(self)
        self.mod = load_module()

    def set_cfg(self, person, **kw):
        p = self.tmp / person / "config.json"
        d = json.loads(p.read_text())
        d.update(kw)
        p.write_text(json.dumps(d))

    def state(self, person):
        return json.loads((self.tmp / person / "state.json").read_text())

    def edit_state(self, person, **kw):
        p = self.tmp / person / "state.json"
        st = json.loads(p.read_text())
        st.update(kw)
        p.write_text(json.dumps(st))

    def cfg(self, person):
        os.environ["RELEVO_HOME"] = str(self.tmp / person)
        try:
            return self.mod.Cfg().load()
        finally:
            del os.environ["RELEVO_HOME"]

    def ring(self, person):
        p = self.cli(person, "ring")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(p.stdout + p.stderr, "")
        return self.tmp / person / "ring"

    # ---- the gate -------------------------------------------------------------------
    def test_v2_20_the_gate_lets_exactly_one_of_many_concurrent_fetches_through(self):
        script = self.tmp / "gate.py"
        script.write_text(GATE_SCRIPT)
        go = time.time() + 1.5
        procs = [subprocess.Popen([sys.executable, str(script), CLI, str(go)], env=self.env("bob"),
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(12)]
        outs = [p.communicate(timeout=60)[0].decode().strip() for p in procs]
        self.assertEqual(outs.count("RESERVED"), 1, outs)
        self.assertEqual(outs.count("REFUSED"), 11, outs)
        st = self.state("bob")
        self.assertIn("fetch_reserved", st)
        self.assertGreater(st["fetch_reserved"]["deadline"], time.time())

    def test_v2_21_gate_rules_reservation_ring_interval_backoff_and_busy_lock(self):
        cfg = self.cfg("bob")
        os.environ["RELEVO_HOME"] = str(self.tmp / "bob")
        self.addCleanup(os.environ.pop, "RELEVO_HOME", None)
        ok, start = self.mod.gate_reserve(cfg, "ring")
        self.assertTrue(ok)
        ok2, until = self.mod.gate_reserve(cfg, "prompt")      # a live reservation stops every kind
        self.assertFalse(ok2)
        self.assertGreater(until, time.time())
        self.mod.gate_finish(cfg, start, True)
        st = self.state("bob")
        self.assertNotIn("fetch_reserved", st)
        self.assertEqual(st["last_fetch"], start)               # the start of the fetch serves rings
        ok3, until = self.mod.gate_reserve(cfg, "ring")         # 10 s between ring-triggered fetches
        self.assertFalse(ok3)
        self.assertAlmostEqual(until, start + 10, delta=0.01)
        # A reservation past its deadline is stale: its holder was killed.
        self.edit_state("bob", fetch_reserved={"pid": 1, "start": 0, "deadline": time.time() - 1},
                        last_ring_attempt=0)
        ok4, s4 = self.mod.gate_reserve(cfg, "ring")
        self.assertTrue(ok4)
        # Failures double the backoff, and a success resets it.
        self.mod.gate_finish(cfg, s4, False)
        self.mod.gate_finish(cfg, s4, False)
        st = self.state("bob")
        self.assertEqual(st["failures"], 2)
        self.edit_state("bob", last_ring_attempt=0)
        ok5, until = self.mod.gate_reserve(cfg, "ring")
        self.assertFalse(ok5)
        self.assertAlmostEqual(until - st["last_failure"], 60, delta=0.01)
        # The gate never waits for the lock: a busy lock is a refusal, at once.
        self.edit_state("bob", failures=0)
        fh = open(str(self.tmp / "bob" / "state.lock"), "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            t = time.monotonic()
            ok6, _ = self.mod.gate_reserve(cfg, "ring")
            self.assertFalse(ok6)
            self.assertLess(time.monotonic() - t, 0.5)
        finally:
            fh.close()

    def test_v2_22_a_live_reservation_stops_the_hook_from_fetching_too(self):
        mid = self.put2("alice", "bob", "alice", body="esperando\n")
        self.edit_state("bob", fetch_reserved={"pid": 1, "start": time.time(), "deadline": time.time() + 30})
        self.assertNotIn("esperando", self.context(self.hook("bob")))
        self.edit_state("bob", fetch_reserved={"pid": 1, "start": 0, "deadline": time.time() - 1})
        self.assertIn("esperando", self.context(self.hook("bob")))
        self.assertIn(mid, self.log("bob"))

    def test_v2_23_ring_pending_is_derived_and_a_tie_is_not_served(self):
        cfg = self.cfg("bob")
        ring = self.ring("bob")
        m = os.stat(str(ring)).st_mtime
        self.assertTrue(self.mod.ring_pending(cfg, {"last_fetch": m - 1}))
        self.assertTrue(self.mod.ring_pending(cfg, {"last_fetch": m}))       # a tie: not served
        self.assertFalse(self.mod.ring_pending(cfg, {"last_fetch": m + 0.01}))
        os.unlink(str(ring))
        self.assertFalse(self.mod.ring_pending(cfg, {"last_fetch": 0}))

    # ---- the doorbell, end to end -----------------------------------------------------
    def test_v2_24_session_start_asks_to_watch_the_ring_only_with_the_doorbell(self):
        self.assertNotIn("watchPaths", json.dumps(self.hook("bob") or {}))
        self.set_cfg("bob", trigger="doorbell")
        out = self.hook("bob")
        self.assertEqual(out["hookSpecificOutput"]["watchPaths"], [str(self.tmp / "bob" / "ring")])
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        # Also when the lock is busy and nothing else is said, and on a prompt never.
        fh = open(str(self.tmp / "bob" / "state.lock"), "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            out = self.hook("bob")
            self.assertEqual(out, {"hookSpecificOutput": {"hookEventName": "SessionStart",
                                                          "watchPaths": [str(self.tmp / "bob" / "ring")]}})
            self.assertIsNone(self.hook("bob", HOOK_PROMPT))
        finally:
            fh.close()

    def test_v2_25_a_ring_fetches_in_the_background_and_the_next_prompt_delivers(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")                                   # fetches; the prompt throttle starts
        mid = self.put2("alice", "bob", "alice", body="timbre\n")
        self.assertIsNone(self.hook("bob", HOOK_PROMPT))   # throttled: nothing new seen yet
        self.edit_state("bob", last_ring_attempt=0)
        ring = self.ring("bob")
        p = self.cli("bob", "hook", input=file_changed(ring).encode())
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))   # shows nothing
        st = self.state("bob")
        self.assertGreater(st["last_fetch"], os.stat(str(ring)).st_mtime)     # the ring is served
        self.assertNotIn("m2:" + mid, st["seen"])                             # nothing read
        out = self.hook("bob", HOOK_PROMPT)               # still inside poll_seconds
        self.assertIn("timbre", self.context(out))

    def test_v2_26_without_the_file_changed_hook_the_next_prompt_fetches_a_pending_ring(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")
        self.put2("alice", "bob", "alice", body="sin hook\n")
        self.assertIsNone(self.hook("bob", HOOK_PROMPT))
        self.ring("bob")
        self.assertIn("sin hook", self.context(self.hook("bob", HOOK_PROMPT)))
        # With the trigger at prompt, a ring changes nothing.
        self.set_cfg("bob", trigger="prompt")
        self.put2("alice", "bob", "alice", body="ignorado\n")
        self.ring("bob")
        self.assertNotIn("ignorado", self.context(self.hook("bob", HOOK_PROMPT)))

    def test_v2_27_file_changed_for_another_path_or_trigger_does_nothing(self):
        self.set_cfg("bob", trigger="doorbell")
        self.ring("bob")
        before = (self.tmp / "bob" / "state.json").read_text()
        other = self.tmp / "bob" / "ring2"
        other.write_text("")
        p = self.cli("bob", "hook", input=file_changed(other).encode())
        self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))
        self.assertEqual((self.tmp / "bob" / "state.json").read_text(), before)
        self.set_cfg("bob", trigger="prompt")
        p = self.cli("bob", "hook", input=file_changed(self.tmp / "bob" / "ring").encode())
        self.assertEqual((self.tmp / "bob" / "state.json").read_text(), before)

    def test_v2_28_one_waiter_per_session(self):
        self.set_cfg("bob", trigger="doorbell")
        ring = self.ring("bob")
        (self.tmp / "bob" / "waiters").mkdir()
        fh = open(str(self.tmp / "bob" / "waiters" / "s.lock"), "a")
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            t = time.monotonic()
            p = self.cli("bob", "hook", input=file_changed(ring, "s").encode())
            self.assertEqual(p.returncode, 0)
            self.assertLess(time.monotonic() - t, 3)
            self.assertNotIn("last_ring_attempt", self.state("bob"))   # it did not fetch
            # Another session's waiter is not held up by it.
            p = self.cli("bob", "hook", input=file_changed(ring, "other").encode())
            self.assertIn("last_ring_attempt", self.state("bob"))
        finally:
            fh.close()

    def test_v2_29_a_ring_that_meets_a_closed_gate_waits_and_is_served(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")
        mid = self.put2("alice", "bob", "alice", body="espera\n")
        # A ring-triggered fetch 8 s ago: the next one has to wait about 2 s.
        self.edit_state("bob", last_ring_attempt=time.time() - 8)
        ring = self.ring("bob")
        t = time.monotonic()
        p = self.cli("bob", "hook", input=file_changed(ring).encode())
        took = time.monotonic() - t
        self.assertEqual(p.returncode, 0)
        self.assertGreater(took, 1.0)
        self.assertLess(took, 15)
        self.assertGreater(self.state("bob")["last_fetch"], os.stat(str(ring)).st_mtime)
        self.assertIn("espera", self.context(self.hook("bob", HOOK_PROMPT)))

    def test_v2_30_concurrent_waiters_and_prompts_deliver_once_and_keep_state_valid(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")
        mids = [self.put2("alice", "bob", "alice", body="carrera %d\n" % i) for i in range(3)]
        self.edit_state("bob", last_ring_attempt=0)
        ring = self.ring("bob")
        procs = [subprocess.Popen([CLI, "hook"], env=self.env("bob"), stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(6)]
        inputs = [file_changed(ring, "s%d" % (i % 3)) if i % 2 == 0 else HOOK_PROMPT for i in range(6)]
        outs = [p.communicate(inputs[i].encode(), timeout=120) for i, p in enumerate(procs)]
        shown = "".join(o[0].decode() for o in outs)
        for i, p in enumerate(procs):
            self.assertEqual(p.returncode, 0)
            self.assertEqual(outs[i][1], b"")
        st = self.state("bob")                       # still valid JSON, nothing lost
        self.assertNotIn("fetch_reserved", st)
        later = json.dumps(self.hook("bob", HOOK_PROMPT) or {}) + json.dumps(self.hook("bob") or {})
        for i in range(3):
            self.assertEqual((shown + later).count("carrera %d" % i), 1, (i, shown, later))

    def test_v2_34_inbox_waits_for_a_reserved_fetch_instead_of_overlapping_it(self):
        self.put2("alice", "bob", "alice", body="en espera\n")
        self.edit_state("bob", fetch_reserved={"pid": 1, "start": time.time(), "deadline": time.time() + 2})
        t = time.monotonic()
        p = self.cli("bob", "inbox")
        self.assertGreater(time.monotonic() - t, 1.5)
        self.assertIn("en espera", p.stdout)

    def test_v2_35_a_prompt_does_not_bypass_the_ring_minimum(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")
        self.put2("alice", "bob", "alice", body="muy seguido\n")
        self.edit_state("bob", last_ring_attempt=time.time() - 2)
        self.ring("bob")
        self.assertIsNone(self.hook("bob", HOOK_PROMPT))           # inside 10 s: no fetch
        self.edit_state("bob", last_ring_attempt=time.time() - 11)
        self.assertIn("muy seguido", self.context(self.hook("bob", HOOK_PROMPT)))
        self.assertGreater(self.state("bob")["last_ring_attempt"], time.time() - 5)   # counted

    def test_v2_36_a_waiting_waiter_stops_when_the_trigger_goes_back_to_prompt(self):
        self.set_cfg("bob", trigger="doorbell")
        self.hook("bob")
        self.edit_state("bob", failures=5, last_failure=time.time())   # backoff: minutes away
        ring = self.ring("bob")
        p = subprocess.Popen([CLI, "hook"], env=self.env("bob"), stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        p.stdin.write(file_changed(ring).encode())
        p.stdin.close()
        time.sleep(1.5)
        self.assertIsNone(p.poll())                                  # it is waiting
        self.set_cfg("bob", trigger="prompt")
        self.assertEqual(p.wait(timeout=10), 0)
        p.stdout.close()
        p.stderr.close()

    def test_v2_37_malformed_settings_fail_closed(self):
        self.put2("alice", "bob", "alice", body="nada\n")
        good = (self.tmp / "bob" / "config.json").read_text()
        for bad in ({"min_format": True}, {"delivery": "loud"}, {"trigger": "wake"}, {"poll_seconds": -1},
                    {"mailbox_id": 7}):
            (self.tmp / "bob" / "config.json").write_text(good)
            self.set_cfg("bob", **bad)
            out = self.hook("bob")
            self.assertNotIn("nada", json.dumps(out))
            self.assertIn("nothing delivered", out["systemMessage"])
        # A malformed pin string is not an error: it only stops format 2.
        (self.tmp / "bob" / "config.json").write_text(good)
        self.set_cfg("bob", mailbox_id="NOT-HEX")
        out = self.hook("bob")
        self.assertNotIn("nada", json.dumps(out))
        self.assertIn("no mailbox id is pinned", out["systemMessage"])

    def test_v2_38_the_decision_cap_counts_decisions_not_read_ids(self):
        for _ in range(3):
            self.put2("mallory", "bob", "mallory", body="retenido\n")
        self.hook("bob")
        mod = self.mod
        mod.SEEN_CAP = 2
        cfg = self.cfg("bob")
        state = self.state("bob")
        for i in range(50):
            state["seen"]["2026010%dT000000Z-%016x" % (i % 9 + 1, i)] = {"status": "accepted", "read": True,
                                                                        "at": "x", "sender": "a", "reason": ""}
        for k in [k for k in state["seen"] if state["seen"][k]["status"] == "held"]:
            del state["seen"][k]                       # as if decided long ago and dropped
        os.environ["RELEVO_HOME"] = str(self.tmp / "bob")
        try:
            mod.check_mailbox(cfg, state, mod.local_tip(cfg), time.time())
        finally:
            del os.environ["RELEVO_HOME"]
        held = [k for k, r in state["seen"].items() if r["status"] == "held"]
        read = [k for k, r in state["seen"].items() if r.get("read")]
        self.assertEqual(len(held), 2)                 # the cap, counted on decisions only
        self.assertEqual(len(read), 50)                # read ids are never dropped

    # ---- settings and commands ----------------------------------------------------------
    def test_v2_31_set_trigger_and_min_format(self):
        cfgfile = self.tmp / "bob" / "config.json"
        for bad in (["trigger", "poll"], ["trigger", "wake"], ["trigger", "loud"], ["min_format", "3"],
                    ["wake", "on"]):
            rc, out = self.run_tty("bob", ["set"] + bad, "")
            self.assertNotEqual(rc, 0, out)
        rc, out = self.run_tty("bob", ["set", "trigger", "doorbell"], "")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_tty("bob", ["set", "min_format", "2"], "")
        self.assertEqual(rc, 0, out)
        rc, out = self.run_tty("bob", ["set", "min_format", "1"], "")
        self.assertNotEqual(rc, 0)
        self.assertIn("only goes up", out)
        d = json.loads(cfgfile.read_text())
        self.assertEqual((d["trigger"], d["min_format"]), ("doorbell", 2))
        p = self.cli("bob", "set", "trigger", "prompt")          # no terminal: refused
        self.assertNotEqual(p.returncode, 0)

    def test_v2_32_ring_needs_a_setup_and_only_touches_the_file(self):
        p = self.cli("nobody", "ring")
        self.assertNotEqual(p.returncode, 0)
        ring = self.ring("bob")
        m1 = os.stat(str(ring)).st_mtime
        time.sleep(0.05)
        self.ring("bob")
        self.assertGreater(os.stat(str(ring)).st_mtime, m1)
        self.assertEqual(ring.read_bytes(), b"")

    def test_v2_33_hooks_json_has_no_async_rewake(self):
        text = (Path(CLI).parent.parent / "hooks" / "hooks.json").read_text()
        self.assertNotIn("asyncRewake", text)
        self.assertNotIn("Stop", json.loads(text)["hooks"])
        fc = json.loads(text)["hooks"]["FileChanged"][0]["hooks"][0]
        self.assertTrue(fc["async"])
        self.assertGreater(fc["timeout"], 900)


class TestMailboxId(World2):
    def test_v2_40_init_refuses_a_wrong_mailbox_id(self):
        import shutil
        shutil.rmtree(str(self.tmp / "carol"))
        rc, out = self.run_tty("carol", ["init", "--remote", str(self.remote), "--me", "carol",
                                         "--signing-key", self.keys["carol"], "--mailbox-id", OTHER_ID], "trust")
        self.assertNotEqual(rc, 0)
        self.assertIn("nothing set up", out)
        self.assertFalse((self.tmp / "carol" / "config.json").exists())

    def test_v2_41_init_without_the_flag_asks_for_the_id(self):
        import shutil
        shutil.rmtree(str(self.tmp / "carol"))
        args = ["init", "--remote", str(self.remote), "--me", "carol", "--signing-key", self.keys["carol"]]
        rc, out = self.run_tty_answers("carol", args, ["trust", OTHER_ID])
        self.assertNotEqual(rc, 0)
        self.assertNotIn(MAILBOX_ID, out.split("Type the mailbox id")[0])   # not shown before it is typed
        shutil.rmtree(str(self.tmp / "carol"), ignore_errors=True)
        rc, out = self.run_tty_answers("carol", args, ["trust", MAILBOX_ID])
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads((self.tmp / "carol" / "config.json").read_text())["mailbox_id"], MAILBOX_ID)

    def test_v2_42_a_changed_id_is_never_accepted_on_its_own(self):
        mid = self.put2("alice", "bob", "alice", mailbox=OTHER_ID, body="otro buzon\n")
        self.forge({".relevo/mailbox": ("100644", ("relevo-mailbox: 2\nid: %s\nformat: 1\n" % OTHER_ID).encode())})
        self.assertNotIn("otro buzon", self.context(self.hook("bob")))
        self.assertIn("another mailbox", self.log("bob"))
        rc, out = self.run_tty_answers("bob", ["trust"], [])
        self.assertEqual(rc, 0, out)
        self.assertIn("Not accepted", out)
        self.assertIn("not accepted", self.cli("bob", "status").stdout)
        self.assertEqual(json.loads((self.tmp / "bob" / "config.json").read_text())["mailbox_id"], MAILBOX_ID)
        # The explicit reset changes only the id; then the message for the new id is delivered.
        rc, out = self.run_tty_answers("bob", ["reset-mailbox-id"], [OTHER_ID])
        self.assertEqual(rc, 0, out)
        self.assertIn(MAILBOX_ID, out)
        self.assertEqual(json.loads((self.tmp / "bob" / "config.json").read_text())["mailbox_id"], OTHER_ID)
        self.assertIn("otro buzon", self.context(self.hook("bob")))
        self.assertIn(mid, self.log("bob"))

    def test_v2_43_trust_pins_the_id_of_an_existing_v1_mailbox(self):
        cfgfile = self.tmp / "bob" / "config.json"
        d = json.loads(cfgfile.read_text())
        del d["mailbox_id"]
        cfgfile.write_text(json.dumps(d))
        self.put2("alice", "bob", "alice", body="antes del pin\n")
        out = self.hook("bob")
        self.assertNotIn("antes del pin", self.context(out))
        self.assertIn("no mailbox id is pinned", out["systemMessage"])
        rc, out = self.run_tty_answers("bob", ["trust"], [MAILBOX_ID])
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(cfgfile.read_text())["mailbox_id"], MAILBOX_ID)
        self.assertIn("antes del pin", self.context(self.hook("bob")))

    def test_v2_44_guard_asks_about_reset_mailbox_id_and_not_about_ring(self):
        def guard(cmd):
            p = self.cli("bob", "guard", input=json.dumps({"tool_input": {"command": cmd}}).encode())
            return json.loads(p.stdout)["hookSpecificOutput"]["permissionDecision"] if p.stdout.strip() else None
        self.assertEqual(guard("relevo reset-mailbox-id"), "ask")
        self.assertIsNone(guard("relevo ring"))


OLD_COMMIT = "5eed6e6"   # main when this was written: the 0.1.1 plugin


def old_binary(dest, commit=OLD_COMMIT):
    """A released binary (0.1.1 by default), from the repository history. None when there is
    no history."""
    repo = Path(CLI).resolve().parent.parent.parent.parent
    p = subprocess.run(["git", "-C", str(repo), "show", commit + ":plugins/relevo/bin/relevo"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if p.returncode != 0:
        return None
    dest.write_bytes(p.stdout)
    os.chmod(str(dest), 0o755)
    return str(dest)


class TestWithRelease011(World2):
    """The new receiver next to the real 0.1.1 binary: same mailbox, same RELEVO_HOME."""

    def setUp(self):
        World2.setUp(self)
        self.old = old_binary(self.tmp / "relevo-0.1.1")
        if self.old is None:
            self.skipTest("no git history with the 0.1.1 binary")

    def old_cli(self, person, *args, input=None):
        p = subprocess.run([self.old] + list(args), input=input, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, env=self.env(person))
        return p.returncode, p.stdout.decode(), p.stderr.decode()

    def test_v2_50_a_011_sender_reaches_the_new_receiver(self):
        rc, out, err = self.old_cli("alice", "send", "--to", "bob", "--level", "notify", input=b"de la 0.1.1\n")
        self.assertEqual(rc, 0, err)
        self.assertIn("de la 0.1.1", self.context(self.hook("bob")))

    def test_v2_51_a_011_receiver_ignores_msg_and_records_nothing_about_it(self):
        self.put2("alice", "bob", "alice", body="solo v2\n")
        v1 = self.send("alice", "bob", "v1 del nuevo")        # the new sender still sends v1
        rc, out, err = self.old_cli("bob", "hook", input=HOOK_START.encode())
        self.assertEqual(rc, 0, err)
        ctx = json.loads(out)["hookSpecificOutput"]["additionalContext"]
        self.assertIn("v1 del nuevo", ctx)
        self.assertNotIn("solo v2", ctx)
        seen = json.loads((self.tmp / "bob" / "state.json").read_text())["seen"]
        self.assertEqual(list(seen), [v1])

    def test_v2_52_the_new_binary_takes_over_a_011_home_without_showing_anything_twice(self):
        cfgfile = self.tmp / "bob" / "config.json"
        d = json.loads(cfgfile.read_text())
        del d["mailbox_id"]                                    # what 0.1.1's init wrote
        cfgfile.write_text(json.dumps(d))
        a = self.send("alice", "bob", "primero")
        rc, out, err = self.old_cli("bob", "hook", input=HOOK_START.encode())
        self.assertIn("primero", out)
        b = self.send("alice", "bob", "segundo")
        out = self.hook("bob")
        self.assertIn("segundo", self.context(out))
        self.assertNotIn("primero", self.context(out))
        # ...and back to 0.1.1: the state the new binary wrote still reads.
        c = self.send("alice", "bob", "tercero")
        rc, out, err = self.old_cli("bob", "hook", input=HOOK_START.encode())
        self.assertEqual(rc, 0, err)
        self.assertIn("tercero", out)
        self.assertNotIn("segundo", out)
