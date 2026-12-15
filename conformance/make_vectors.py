#!/usr/bin/env python3
"""Write the reader test vectors of docs/protocol.md, section 9, into conformance/vectors/.

Each vector is one JSON file: a mailbox (its files, with git modes), a receiver (who it is,
its pinned mailbox id and signers, its local revocations, the time) and the outcome
expected for every message under msg/<me>/. The keys in conformance/keys/ are test keys,
published on purpose; never use them for anything else.

Ed25519 SSH signatures are deterministic, so running this again with the same keys gives
the same files. Only the public keys are in the repository: without the private ones, this
script creates a new key set, and every vector changes (the outcomes stay the same).

The format 3 vectors (encrypted, at the end) are sent to `dave`, whose private key IS in the
repository: a reader needs it to decrypt them. age encryption is randomized, so those vectors
change on every run (the outcomes stay the same). They need `age` on PATH.
"""
import base64
import json
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
KEYS = HERE / "keys"
OUT = HERE / "vectors"

NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
PIN = "7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e"
OTHER = "0123456789abcdef0123456789abcdef"


def stamp(t):
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def pub(name):
    t, b = (KEYS / (name + ".pub")).read_text().split()[:2]
    return t, b


def signers(*names, under=None):
    under = under or {}
    lines = []
    for n in names:
        t, b = pub(n)
        lines.append('%s namespaces="git" %s %s' % (under.get(n, n), t, b))
    return "".join(l + "\n" for l in lines)


def revoked(*names):
    return "".join("%s %s\n" % pub(n) for n in names)


_counter = [0]


def new_id(t=None):
    _counter[0] += 1
    t = t or NOW - timedelta(hours=1)
    return "%s-%016x" % (t.strftime("%Y%m%dT%H%M%SZ"), 0xa1b2c3d400000000 + _counter[0])


def message(frm="alice", to="bob", mid=None, created=None, expires=None, level="notify",
            body="The payments API changed: amount is now in cents.\n", mailbox=PIN, version=2,
            envelope=None, rest=None):
    created = created or NOW - timedelta(hours=1)
    expires = expires or created + timedelta(days=7)
    mid = mid or new_id(created)
    env = envelope if envelope is not None else (
        "relevo: %d\nmailbox: %s\nfrom: %s\nto: %s\nid: %s\nexpires: %s\n"
        % (version, mailbox, frm, to, mid, stamp(expires)))
    r = rest if rest is not None else "created: %s\nlevel: %s\n---\n" % (stamp(created), level)
    return mid, (env + r + body).encode("utf-8")


def sign(data, key, namespace="relevo-msg"):
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "m.md"
        f.write_bytes(data)
        subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-n", namespace, "-f", str(KEYS / key), str(f)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return (Path(d) / "m.md.sig").read_bytes()


def f(path, data, mode="100644"):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return {"path": path, "mode": mode, "base64": base64.b64encode(data).decode()}


def pair(mid, data, sig, to="bob", name=None, md_mode="100644", sig_mode="100644"):
    name = name or mid
    out = [f("msg/%s/%s.md" % (to, name), data, md_mode)]
    if sig is not None:
        out.append(f("msg/%s/%s.sig" % (to, name), sig, sig_mode))
    return out


def base_mailbox(allowed=None, revoked_text=None):
    files = [f(".relevo/mailbox", "relevo-mailbox: 2\nid: %s\nformat: 2\n" % PIN),
             f(".relevo/allowed_signers", allowed if allowed is not None else signers("alice", "bob", "carol"))]
    if revoked_text is not None:
        files.append(f(".relevo/revoked_keys", revoked_text))
    return files


def receiver(pinned=None, local_rev="", pin=PIN, me="bob"):
    r = {"me": me, "now": stamp(NOW),
         "pinned_allowed_signers": pinned if pinned is not None else signers("alice", "bob", "carol"),
         "local_revoked_keys": local_rev}
    if pin is not None:
        r["mailbox_pin"] = pin
    return r


VECTORS = []


def vector(name, section, description, files, expect, recv=None, halt=False):
    VECTORS.append({"name": name, "section": section, "description": description,
                    "receiver": recv or receiver(), "mailbox": {"files": files},
                    "expect": {"halt": halt, "messages": expect}})


def ok(body=None):
    e = {"outcome": "accepted", "reason": None}
    if body is not None:
        e["body"] = body
    return e


def rej(reason):
    return {"outcome": "rejected", "reason": reason}


def out(outcome):
    return {"outcome": outcome, "reason": None}


def ensure_keys():
    KEYS.mkdir(exist_ok=True)
    if not (KEYS / "dave").exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                        "relevo-conformance-dave DECRYPTION TEST KEY, PUBLISHED ON PURPOSE",
                        "-f", str(KEYS / "dave")], check=True)
    if all((KEYS / n).exists() for n in ("alice", "bob", "carol")):
        return
    for n in ("alice", "bob", "carol"):
        for suffix in ("", ".pub"):
            if (KEYS / (n + suffix)).exists():
                (KEYS / (n + suffix)).unlink()
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C",
                        "relevo-conformance-%s TEST ONLY" % n, "-f", str(KEYS / n)], check=True)


def build():
    # ---- accepted ----------------------------------------------------------------------
    mid, d = message()
    vector("accept-basic", "5", "A good message from a trusted colleague.",
           base_mailbox() + pair(mid, d, sign(d, "alice")),
           {mid + ".md": ok("The payments API changed: amount is now in cents.\n")})

    mid, d = message(body="", level="suggest")
    vector("accept-empty-body-suggest", "4", "An empty body and level suggest are allowed.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok("")})

    body = "line one‮ reversed​ hidden\U000e0041tag\x07bell\nline two\n"
    mid, d = message(body=body)
    vector("accept-body-is-cleaned", "6.4",
           "Bidi, zero-width, tag and control characters are removed before the model sees the body.",
           base_mailbox() + pair(mid, d, sign(d, "alice")),
           {mid + ".md": ok("line one reversed hiddentagbell\nline two\n")})

    c = NOW + timedelta(seconds=300)
    mid, d = message(created=c, expires=c + timedelta(days=1))
    vector("accept-created-at-skew-limit", "5.8", "created exactly 5 minutes ahead is still accepted.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok()})

    c = NOW - timedelta(days=2)
    mid, d = message(created=c, expires=c + timedelta(days=30))
    vector("accept-max-lifetime", "5.8", "expires exactly 30 days after created is accepted.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok()})

    mid, d = message()
    extra = [f("msg/bob/notes.sig", sign(d, "alice"))]
    vector("accept-lone-signature-ignored", "5",
           "A .sig with no .md next to it is not a message and has no outcome.",
           base_mailbox() + pair(mid, d, sign(d, "alice")) + extra, {mid + ".md": ok()})

    # ---- expired, held, newer ------------------------------------------------------------
    c = NOW - timedelta(days=10)
    mid, d = message(created=c, expires=c + timedelta(days=7))
    vector("expired", "5.8", "A good message whose expiry has passed is recorded as expired, never shown.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": out("expired")})

    mid, d = message(frm="carol")
    vector("held-not-pinned", "5.3",
           "carol is in the mailbox's list but the receiver never pinned her key: held, not rejected.",
           base_mailbox() + pair(mid, d, sign(d, "carol")), {mid + ".md": out("held")},
           recv=receiver(pinned=signers("alice", "bob")))

    mid, d = message(frm="carol")
    vector("held-not-in-mailbox-list", "5.3",
           "carol is pinned but no longer in the mailbox's current list: not effective, so held.",
           base_mailbox(allowed=signers("alice", "bob")) + pair(mid, d, sign(d, "carol")),
           {mid + ".md": out("held")})

    mid, d = message()
    vector("held-key-under-two-principals", "3.2",
           "The mailbox lists alice's key under alice and eve: trusted for neither, so held.",
           base_mailbox(allowed=signers("alice", "bob", "carol") + signers("alice", under={"alice": "eve"}))
           + pair(mid, d, sign(d, "alice")), {mid + ".md": out("held")})

    t, b = pub("alice")
    allowed = 'alice cert-authority %s %s\n' % (t, b) + signers("bob", "carol")
    mid, d = message()
    vector("held-invalid-signer-line-ignored", "3.2",
           "An alice line with a forbidden option is ignored when receiving, so her key is not effective.",
           base_mailbox(allowed=allowed) + pair(mid, d, sign(d, "alice")), {mid + ".md": out("held")})

    mid, d = message(version=4, rest="created: %s\nlevel: notify\npriority: high\n---\n" % stamp(NOW))
    vector("newer-version", "5.6",
           "relevo: 4 with a good envelope and signature: newer (the person is told to update).",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": out("newer")})

    # ---- rejected: files and names -----------------------------------------------------
    mid, d = message()
    vector("reject-bad-name", "5.1", "A .md whose name is not an id.",
           base_mailbox() + pair(mid, d, sign(d, "alice"), name="hello"), {"hello.md": rej("bad-name")})

    mid, d = message()
    vector("reject-subfolder", "5.1", "A file in a subfolder of msg/<me>/ is not a message.",
           base_mailbox() + [f("msg/bob/sub/%s.md" % mid, d)], {"sub/%s.md" % mid: rej("bad-name")})

    mid, d = message()
    vector("reject-no-signature", "5.1", "A .md with no .sig.",
           base_mailbox() + pair(mid, d, None), {mid + ".md": rej("no-signature")})

    mid, d = message()
    vector("reject-md-symlink", "5.1", "The .md is a symlink (git mode 120000).",
           base_mailbox() + pair(mid, b"../../.relevo/mailbox", sign(d, "alice"), md_mode="120000"),
           {mid + ".md": rej("not-regular")})

    mid, d = message()
    vector("reject-sig-executable", "5.1", "The .sig has mode 100755.",
           base_mailbox() + pair(mid, d, sign(d, "alice"), sig_mode="100755"),
           {mid + ".md": rej("not-regular")})

    mid, d = message(body="x" * 16400)
    vector("reject-too-large", "5.1", "The .md is over 16384 bytes, even with a good signature.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("too-large")})

    mid, d = message()
    vector("reject-sig-too-large", "5.1", "The .sig is over 8192 bytes.",
           base_mailbox() + pair(mid, d, sign(d, "alice") + b"\n" * 8200), {mid + ".md": rej("too-large")})

    # ---- rejected: envelope ------------------------------------------------------------
    mid = new_id()
    env = "relevo: 2\nfrom: alice\nmailbox: %s\nto: bob\nid: %s\nexpires: %s\n" % (
        PIN, mid, stamp(NOW + timedelta(days=6)))
    _, d = message(mid=mid, envelope=env)
    vector("reject-envelope-order", "4", "mailbox and from swapped: the envelope order is fixed.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid, d = message(version=1)
    vector("reject-version-1-under-msg", "5.2", "relevo: 1 is not allowed under msg/.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid, d = message()
    d = d.replace(b"\n", b"\r\n")
    vector("reject-crlf", "4", "Lines end in CRLF: the envelope does not parse.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid, d = message()
    d = d.replace(b"bob", b"Bob", 1)
    vector("reject-uppercase-principal", "4", "to: Bob does not match the principal regex.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid = new_id()
    env = "relevo: 2\nmailbox: %s\nfrom: alice\nto: bob\nid: %s\nexpires: 2026-02-30T10:00:00Z\n" % (PIN, mid)
    _, d = message(mid=mid, envelope=env)
    vector("reject-impossible-date", "4", "expires is February 30th.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid, d = message()
    d = d.replace(b"cents", b"\xff\xfe")
    vector("reject-not-utf8", "4", "The file is not valid UTF-8.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    # ---- rejected: signature -----------------------------------------------------------
    mid, d = message()
    sig = sign(d, "alice")
    d2 = d.replace(b"cents", b"euros")
    vector("reject-tampered-body", "5.3", "The body was changed after signing.",
           base_mailbox() + pair(mid, d2, sig), {mid + ".md": rej("bad-signature")})

    mid, d = message()
    vector("reject-wrong-namespace", "4", "Signed with namespace git instead of relevo-msg.",
           base_mailbox() + pair(mid, d, sign(d, "alice", namespace="git")), {mid + ".md": rej("bad-signature")})

    mid, d = message()
    vector("reject-sig-garbage", "5.3", "The .sig is not an SSH signature at all.",
           base_mailbox() + pair(mid, d, b"not a signature\n"), {mid + ".md": rej("bad-signature")})

    mid, d = message()
    vector("reject-revoked-in-mailbox", "3.3", "alice's key is in the mailbox's revoked_keys.",
           base_mailbox(revoked_text=revoked("alice")) + pair(mid, d, sign(d, "alice")),
           {mid + ".md": rej("revoked")})

    mid, d = message()
    vector("reject-revoked-locally", "2",
           "alice's key is only in the receiver's local list (the mailbox's line was deleted): still revoked.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("revoked")},
           recv=receiver(local_rev=revoked("alice")))

    mid, d = message(frm="alice")
    vector("reject-from-is-not-signer", "5.3", "Says from: alice, signed by carol (a trusted key, for carol).",
           base_mailbox() + pair(mid, d, sign(d, "carol")), {mid + ".md": rej("wrong-signer")})

    # ---- rejected: binding to receiver, mailbox, path ----------------------------------
    mid, d = message(to="carol")
    vector("reject-not-for-me", "5.5", "A real message for carol, copied into bob's folder.",
           base_mailbox() + pair(mid, d, sign(d, "alice"), to="bob"), {mid + ".md": rej("not-for-me")})

    mid, d = message(mailbox=OTHER)
    vector("reject-other-mailbox", "5.5", "A real message signed for another team's mailbox, replayed here.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("other-mailbox")})

    mid, d = message(mailbox=OTHER, version=4, rest="created: %s\nlevel: notify\n---\n" % stamp(NOW))
    vector("reject-newer-other-mailbox", "5.6",
           "A newer-format message for another mailbox is an ordinary rejection, not a notice.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("other-mailbox")})

    mid, d = message()
    other_name = new_id()
    vector("reject-id-mismatch", "5.5", "The file is named with a different valid id.",
           base_mailbox() + pair(mid, d, sign(d, "alice"), name=other_name),
           {other_name + ".md": rej("id-mismatch")})

    # ---- rejected: rest of version 2 and dates -----------------------------------------
    mid, d = message(rest="created: %s\nlevel: notify\nreply-to: mallory\n---\n" % stamp(NOW - timedelta(hours=1)))
    vector("reject-unknown-key", "4", "An extra key after level: the v2 key set is closed.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-header")})

    mid, d = message(rest="level: notify\ncreated: %s\n---\n" % stamp(NOW - timedelta(hours=1)))
    vector("reject-created-level-swapped", "4", "level before created.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-header")})

    mid, d = message(level="act")
    vector("reject-level-act", "4", "There is no level that asks the agent to act.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-level")})

    c = NOW + timedelta(seconds=301)
    mid, d = message(created=c, expires=c + timedelta(days=1))
    vector("reject-created-future", "5.8", "created more than 5 minutes in the future.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("future-created")})

    c = NOW - timedelta(days=2)
    mid, d = message(created=c, expires=c + timedelta(days=30, seconds=1))
    vector("reject-lifetime-over-30-days", "5.8", "expires one second past 30 days after created.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-expiry")})

    c = NOW - timedelta(hours=1)
    mid, d = message(created=c, expires=c - timedelta(seconds=1))
    vector("reject-expires-before-created", "5.8", "expires before created.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-expiry")})

    # ---- edges found by the independent implementation ------------------------------
    c = NOW - timedelta(days=7)
    mid, d = message(created=c, expires=NOW)
    vector("expired-at-exact-expiry", "5.8", "now equals expires: the message has expired.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": out("expired")})

    mid, d = message(body="line one\r\nline two\r\n")
    vector("accept-body-with-crlf", "4",
           "Header lines end in LF; a CR inside the body is allowed and removed by cleaning.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok("line one\nline two\n")})

    mid, d = message()
    d = d.replace(b"relevo: 2\n", b"relevo: 02\n", 1)
    vector("reject-version-leading-zero", "4", "relevo: 02 is not a valid version number.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-envelope")})

    mid, d = message(body="")
    d = d[:-1]   # the file ends with "---" and no newline
    vector("accept-separator-without-newline", "4", "A file that ends right after --- has an empty body.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok("")})

    mid, d = message()
    files = [x for x in base_mailbox() if x["path"] != ".relevo/allowed_signers"]
    files.append(f(".relevo/allowed_signers", signers("alice", "bob", "carol"), mode="100755"))
    vector("accept-signer-list-any-mode", "3.2",
           "The mailbox's signer list is read whatever its git mode: any writer could write the same text.",
           files + pair(mid, d, sign(d, "alice")), {mid + ".md": ok()})

    mid, d = message()
    vector("halt-revocation-list-not-regular", "3.3",
           "The mailbox's revoked_keys exists but is not a regular file: nothing is delivered.",
           base_mailbox() + [f(".relevo/revoked_keys", "", mode="100755")] + pair(mid, d, sign(d, "alice")),
           {}, halt=True)

    mid, d = message()
    raw = signers("alice", "bob", "carol").replace(" ssh-ed25519 ", " ssh-ed25519 ", 1)
    lines = raw.split("\n")
    lines[0] = lines[0] + " comment-\udcff"
    allowed_bytes = "\n".join(lines).encode("utf-8", "surrogateescape")
    files = [x for x in base_mailbox() if x["path"] != ".relevo/allowed_signers"]
    files.append(f(".relevo/allowed_signers", allowed_bytes))
    vector("accept-invalid-utf8-in-signer-comment", "3.2",
           "A byte that is not UTF-8 in the comment of alice's line changes nothing: she is trusted.",
           files + pair(mid, d, sign(d, "alice")), {mid + ".md": ok()})

    c = NOW - timedelta(days=10)
    mid, d = message(version=4, created=c, expires=c + timedelta(days=7),
                     rest="created: %s\nlevel: notify\n---\n" % stamp(c))
    vector("expired-newer-version", "5.6",
           "A newer-format message that has expired is expired, not newer: no update notice for it.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": out("expired")})

    # ---- re: the message this one answers (optional, since 0.5; docs/sessions.md)
    c = NOW - timedelta(hours=1)
    answered = "20261209T090000Z-0f0e0d0c0b0a0908"
    mid, d = message(created=c, rest="created: %s\nlevel: notify\nre: %s\n---\n" % (stamp(c), answered),
                     body="Yes: use cents everywhere.\n")
    vector("accept-reply-with-re", "4",
           "A reply names the message it answers with `re`, after `level`. Accepted.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": ok("Yes: use cents everywhere.\n")})
    mid, d = message(created=c, rest="created: %s\nlevel: notify\nre: not-an-id\n---\n" % stamp(c))
    vector("reject-re-not-an-id", "4",
           "`re` must have the id form.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-header")})
    mid, d = message(created=c, rest="created: %s\nlevel: notify\nre: %s\nre: %s\n---\n" % (stamp(c), answered, answered))
    vector("reject-re-twice", "4",
           "`re` at most once.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-header")})
    mid, d = message(created=c, rest="created: %s\nre: %s\nlevel: notify\n---\n" % (stamp(c), answered))
    vector("reject-re-before-level", "4",
           "`re` comes after `level`, not before.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {mid + ".md": rej("bad-header")})

    # ---- whole-mailbox stops -----------------------------------------------------------
    mid, d = message()
    vector("halt-invalid-revocation-line", "3.3",
           "An invalid line in the mailbox's revoked_keys stops all delivery, good messages included.",
           base_mailbox(revoked_text="ssh-ed25519 not-base64!!\n") + pair(mid, d, sign(d, "alice")),
           {}, halt=True)

    mid, d = message()
    vector("halt-no-pin", "5.5", "The receiver has no pinned mailbox id: nothing is delivered.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {}, recv=receiver(pin=None), halt=True)

    mid, d = message()
    vector("halt-bad-local-pinned-file", "2",
           "The receiver's own pinned signers file has an invalid line: nothing is delivered.",
           base_mailbox() + pair(mid, d, sign(d, "alice")), {},
           recv=receiver(pinned=signers("alice") + "garbage line\n"), halt=True)

    # ---- several at once ---------------------------------------------------------------
    m1, d1 = message(body="first\n")
    m2, d2 = message(frm="carol", body="second\n")
    m3, d3 = message(body="third\n")
    vector("mixed", "5", "Three messages: each decided on its own.",
           base_mailbox() + pair(m1, d1, sign(d1, "alice")) + pair(m2, d2, sign(d2, "alice"))
           + pair(m3, d3, sign(d3, "alice")),
           {m1 + ".md": ok("first\n"), m2 + ".md": rej("wrong-signer"), m3 + ".md": ok("third\n")})


# ---- format 3: encrypted (docs/encryption.md) --------------------------------------------

def encrypt(plain, *names):
    with tempfile.TemporaryDirectory() as d:
        rf = Path(d) / "r"
        rf.write_text("".join("%s %s\n" % pub(n) for n in names))
        return subprocess.run(["age", "-e", "-a", "-R", str(rf)], input=plain, check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout.decode()


def sealed_text(frm="alice", to="dave", mid=None, level="notify", body="The staging password rotated.\n",
                mailbox=PIN, re_id=None, head=None, pad=True):
    text = head if head is not None else "relevo: 3\nmailbox: %s\nfrom: %s\nto: %s\nid: %s\nlevel: %s\n%s---\n" % (
        mailbox, frm, to, mid, level, "re: %s\n" % re_id if re_id else "")
    data = (text + body).encode("utf-8")
    return data + b"\0" * (-len(data) % 512 if pad else 0)


def message3(frm="alice", to="dave", mid=None, created=None, expires=None, armor=None, rest=None,
             mailbox=PIN, **sealed):
    """A format 3 file: the envelope, `created`, `---`, then the age armor (by default the
    sealed text for this same message, encrypted to dave)."""
    created = created or NOW - timedelta(hours=1)
    expires = expires or created + timedelta(days=7)
    mid = mid or new_id(created)
    if armor is None:
        armor = encrypt(sealed_text(frm=frm, to=to, mid=mid, mailbox=mailbox, **sealed), "dave")
    env = "relevo: 3\nmailbox: %s\nfrom: %s\nto: %s\nid: %s\nexpires: %s\n" % (mailbox, frm, to, mid, stamp(expires))
    r = rest if rest is not None else "created: %s\n---\n" % stamp(created)
    return mid, (env + r + armor).encode("utf-8")


def dave_receiver(decrypt=True, min_format=None):
    r = receiver(me="dave")
    if decrypt:
        r["decrypt_key"] = (KEYS / "dave").read_text()
    if min_format:
        r["min_format"] = min_format
    return r


def build3():
    mb = base_mailbox(allowed=signers("alice", "bob", "carol", "dave"))
    body = "The staging password rotated.\n"

    mid, d = message3()
    vector("accept-encrypted", "5.10", "A format 3 message, encrypted to dave's key: decrypted and accepted.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": ok(body)}, recv=dave_receiver())

    answered = "20261209T090000Z-0f0e0d0c0b0a0908"
    mid, d = message3(level="suggest", re_id=answered, body="Rotate yours too.\n")
    vector("accept-encrypted-reply", "5.10", "Level and `re` travel inside the encrypted text. Accepted.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": ok("Rotate yours too.\n")},
           recv=dave_receiver())

    mid, d = message3(armor=encrypt(b"x", "dave").replace("BEGIN", "START"))
    vector("reject-encrypted-not-armor", "5.7", "After `---`, a format 3 file holds one age file in ASCII armor.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-ciphertext")},
           recv=dave_receiver())

    mid, d = message3(rest="created: %s\nlevel: notify\n---\n" % stamp(NOW - timedelta(hours=1)))
    vector("reject-encrypted-level-outside", "5.7",
           "In format 3 the level is inside the encrypted text: a `level` line in the header is refused.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-header")}, recv=dave_receiver())

    c = NOW - timedelta(days=10)
    garbage = "-----BEGIN AGE ENCRYPTED FILE-----\nbm90IGFuIGFnZSBmaWxl\n-----END AGE ENCRYPTED FILE-----\n"
    mid, d = message3(created=c, expires=c + timedelta(days=7), armor=garbage)
    vector("expired-encrypted-never-decrypted", "5.9",
           "An expired format 3 message is expired: it is not decrypted, so its broken ciphertext does not matter.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": out("expired")}, recv=dave_receiver())

    mid, d = message3(armor=garbage)
    vector("reject-encrypted-garbage", "5.10", "Armor that is not an age file: rejected, could not be decrypted.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-ciphertext")},
           recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(sealed_text(mid=mid), "carol"))
    vector("reject-encrypted-to-another-key", "5.10",
           "Encrypted to carol's key, addressed to dave: dave's key opens nothing, so it is rejected.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("not-for-my-key")}, recv=dave_receiver())

    mid, d = message3()
    vector("locked-no-decryption-key", "5.10",
           "A good format 3 message, but the receiver has no key it can decrypt with here: locked, kept, not shown.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": out("locked")},
           recv=dave_receiver(decrypt=False))

    # Ciphertext copied: alice's sealed text, taken into a message carol signs as her own.
    stolen = new_id()
    armor = encrypt(sealed_text(mid=stolen), "dave")
    mid = new_id()
    _, d = message3(frm="carol", mid=mid, armor=armor)
    vector("reject-encrypted-copied-ciphertext", "5.10",
           "carol re-signs alice's ciphertext under her own name: the sealed from/id do not match the envelope.",
           mb + pair(mid, d, sign(d, "carol"), to="dave"), {mid + ".md": rej("sealed-mismatch")},
           recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(sealed_text(mid=mid, mailbox=OTHER), "dave"))
    vector("reject-encrypted-sealed-other-mailbox", "5.10",
           "The envelope names this mailbox but the sealed text another one: rejected.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("sealed-mismatch")}, recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(sealed_text(mid=mid, level="act"), "dave"))
    vector("reject-encrypted-level-act", "5.10", "Inside the encrypted text, only notify and suggest are levels.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-level")}, recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(sealed_text(mid=mid) + b"x", "dave"))
    vector("reject-encrypted-bad-padding", "5.10", "After the first NUL byte, only NUL bytes may follow.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-sealed")}, recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(b"just some text\n", "dave"))
    vector("reject-encrypted-no-sealed-header", "5.10", "The decrypted text must start with the sealed header.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": rej("bad-sealed")}, recv=dave_receiver())

    mid = new_id()
    _, d = message3(mid=mid, armor=encrypt(sealed_text(mid=mid, pad=False), "dave"))
    vector("accept-encrypted-unpadded", "5.10", "Padding is optional for the reader: no NUL bytes is fine.",
           mb + pair(mid, d, sign(d, "alice"), to="dave"), {mid + ".md": ok(body)}, recv=dave_receiver())

    # The receiver's floor: min_format 3 refuses the clear.
    m2, d2 = message(to="dave")
    m3, d3 = message3()
    vector("min-format-3-refuses-clear", "5.2",
           "A receiver with min_format 3 refuses format 2 (in the clear) and accepts format 3.",
           mb + pair(m2, d2, sign(d2, "alice"), to="dave") + pair(m3, d3, sign(d3, "alice"), to="dave"),
           {m2 + ".md": rej("below-min-format"), m3 + ".md": ok(body)}, recv=dave_receiver(min_format=3))


def main():
    ensure_keys()
    build()
    build3()
    OUT.mkdir(exist_ok=True)
    for old in OUT.glob("*.json"):
        old.unlink()
    for i, v in enumerate(VECTORS, 1):
        (OUT / ("%02d-%s.json" % (i, v["name"]))).write_text(json.dumps(v, indent=1, ensure_ascii=False) + "\n")
    print("wrote %d vectors" % len(VECTORS), file=sys.stderr)


if __name__ == "__main__":
    main()
