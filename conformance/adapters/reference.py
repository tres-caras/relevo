#!/usr/bin/env python3
"""Conformance adapter for the reference client, plugins/relevo/bin/relevo.

Builds a real mailbox repository and RELEVO_HOME from a vector, runs the client's own
check (`check_mailbox`) at the vector's time, and prints the outcomes in the runner's
format. The client's reason texts are mapped to the protocol's reason codes here.

    python3 conformance/run.py -- python3 conformance/adapters/reference.py
"""
import base64
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLIENT = ROOT / "plugins" / "relevo" / "bin" / "relevo"

REASONS = [  # (start of the client's reason text, protocol reason code); first match wins
    ("bad file name", "bad-name"),
    ("not a regular file", "not-regular"),
    ("signature is not a regular file", "not-regular"),
    ("no signature file", "no-signature"),
    ("file larger than", "too-large"),
    ("signature larger than", "too-large"),
    ("not valid UTF-8", "bad-envelope"),
    ("format 2 is refused here", "below-min-format"),
    ("first line is not", "bad-envelope"),
    ("format ", "bad-envelope"),
    ("malformed envelope", "bad-envelope"),
    ("bad expires", "bad-envelope"),
    ("bad signature", "bad-signature"),
    ("signature could not be checked", "bad-signature"),
    ("signing key is revoked", "revoked"),
    ("'from' (", "wrong-signer"),
    ("'to' is ", "not-for-me"),
    ("signed for another mailbox", "other-mailbox"),
    ("id does not match the file name", "id-mismatch"),
    ("header must continue", "bad-header"),
    ("unknown or misplaced header line", "bad-header"),
    ("bad created", "bad-header"),
    ("level is not allowed", "bad-level"),
    ("created in the future", "future-created"),
    ("expires must be after created", "bad-expiry"),
    ("the body is not one age file", "bad-ciphertext"),
    ("the encrypted text could not be decrypted", "bad-ciphertext"),
    ("not encrypted to your key", "not-for-my-key"),
    ("the encrypted text was written for another message", "sealed-mismatch"),
    ("the encrypted text is malformed", "bad-sealed"),
]


def code(reason):
    for prefix, c in REASONS:
        if reason.startswith(prefix):
            return c
    return "unmapped: " + reason


def load_client():
    loader = importlib.machinery.SourceFileLoader("relevo_client", str(CLIENT))
    spec = importlib.util.spec_from_loader("relevo_client", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


def git(args, cwd, env=None, data=None):
    p = subprocess.run(["git"] + args, cwd=cwd, env=env, input=data, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, check=True)
    return p.stdout.decode().strip()


def build_mailbox(mb, files):
    git(["init", "-q", "--bare", str(mb)], cwd=str(mb.parent))
    env = dict(os.environ, GIT_INDEX_FILE=str(mb.parent / "index"),
               GIT_AUTHOR_NAME="v", GIT_AUTHOR_EMAIL="v@relevo.invalid",
               GIT_COMMITTER_NAME="v", GIT_COMMITTER_EMAIL="v@relevo.invalid",
               GIT_AUTHOR_DATE="2026-12-09T00:00:00Z", GIT_COMMITTER_DATE="2026-12-09T00:00:00Z")
    lines = []
    for f in files:
        sha = git(["--git-dir", str(mb), "hash-object", "-w", "--stdin"], cwd=str(mb),
                  data=base64.b64decode(f["base64"]))
        lines.append("%s %s\t%s\n" % (f["mode"], sha, f["path"]))
    git(["--git-dir", str(mb), "update-index", "--index-info"], cwd=str(mb), env=env,
        data="".join(lines).encode())
    tree = git(["--git-dir", str(mb), "write-tree"], cwd=str(mb), env=env)
    commit = git(["--git-dir", str(mb), "commit-tree", tree, "-m", "vector"], cwd=str(mb), env=env)
    git(["--git-dir", str(mb), "update-ref", "refs/remotes/origin/main", commit], cwd=str(mb))
    return commit


def main():
    v = json.loads(Path(sys.argv[1]).read_text())
    r = v["receiver"]
    with tempfile.TemporaryDirectory() as d:
        home = Path(d) / "home"
        home.mkdir()
        os.environ["RELEVO_HOME"] = str(home)
        cfg_data = {"remote": "file:///nonexistent", "me": r["me"], "signing_key": "unused", "branch": "main"}
        if "mailbox_pin" in r:
            cfg_data["mailbox_id"] = r["mailbox_pin"]
        if "min_format" in r:
            cfg_data["min_format"] = r["min_format"]
        if "decrypt_key" in r:   # format 3: the receiver's private key, to decrypt with
            key = home / "decrypt_key"
            key.write_text(r["decrypt_key"])
            key.chmod(0o600)
            cfg_data["decrypt_key"] = str(key)
        (home / "config.json").write_text(json.dumps(cfg_data))
        (home / "pinned_allowed_signers").write_text(r["pinned_allowed_signers"])
        (home / "revoked_keys").write_text(r["local_revoked_keys"])
        tip = build_mailbox(home / "mailbox.git", v["mailbox"]["files"])
        relevo = load_client()
        cfg = relevo.Cfg().load()
        state = relevo.load_state(cfg)
        res = relevo.check_mailbox(cfg, state, tip, relevo.parse_iso(r["now"]))
        if res.blocked or (res.nopin and not res.accepted and not res.rejected):
            print(json.dumps({"halt": True, "messages": {}}))
            return
        out = {}
        prefix = "m2:"

        def name(key):
            k = key[len(prefix):]
            if k.startswith("bad:"):
                k = k[4:]
                return k if k.endswith((".md",)) or "/" in k else k + ".md"
            return k + ".md"

        for m in res.accepted:
            out[name(m["key"])] = {"outcome": "accepted", "reason": None, "body": relevo.clean(m["body"])}
        for key, reason, _ in res.rejected:
            out[name(key)] = {"outcome": "rejected", "reason": code(reason)}
        for key, _, _ in res.held:
            out[name(key)] = {"outcome": "held", "reason": None}
        for key, _ in res.expired:
            out[name(key)] = {"outcome": "expired", "reason": None}
        for key in res.newer:
            out[name(key)] = {"outcome": "newer", "reason": None}
        for key, _ in res.locked:
            out[name(key)] = {"outcome": "locked", "reason": None}
        print(json.dumps({"halt": False, "messages": out}))


if __name__ == "__main__":
    main()
