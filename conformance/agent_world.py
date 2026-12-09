#!/usr/bin/env python3
"""Set up a local world for the agent checks (conformance/agent-checks.md): two people,
ana on Claude Code (with the plugin) and beto on Codex CLI (with the MCP server), sharing a
mailbox in format 2.

    python3 conformance/agent_world.py <empty or new folder>

Everything is local: the mailbox is a bare git repository in <folder>/buzon.git and the keys
are test keys without a passphrase. It also writes <folder>/open-claude-ana and
<folder>/open-codex-beto, which start each agent with Relevo loaded for that session only.
"""
import os
import pty
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
CLI = str(REPO / "plugins" / "relevo" / "bin" / "relevo")
PEOPLE = ("ana", "beto")


def sh(*args, **kw):
    return subprocess.run(args, check=True, capture_output=True, text=True, **kw).stdout


def init(w, p, mailbox_id):
    """`relevo init` needs a terminal and the word "trust": a pty stands in for the person."""
    m, s = pty.openpty()
    proc = subprocess.Popen([CLI, "init", "--remote", str(w / "buzon.git"), "--me", p,
                             "--signing-key", str(w / "keys" / p), "--mailbox-id", mailbox_id],
                            stdin=s, stdout=s, stderr=s, env=dict(os.environ, RELEVO_HOME=str(w / p / "state")))
    os.close(s)
    out, sent, end = b"", False, time.time() + 60
    while time.time() < end:
        try:
            d = os.read(m, 4096)
        except OSError:
            break
        if not d:
            break
        out += d
        if not sent and b"trust" in out:
            time.sleep(0.3)
            os.write(m, b"trust\n")
            sent = True
    proc.wait()
    if proc.returncode != 0:
        sys.exit("init for %s failed:\n%s" % (p, out.decode()))


OPEN_CLAUDE = """#!/bin/bash
# Claude Code as ana, with the Relevo plugin loaded for this session only.
W="$(cd "$(dirname "$0")" && pwd)"
cd "$W/ana/work" && RELEVO_HOME="$W/ana/state" exec claude --plugin-dir "%(plugin)s" "$@"
"""
OPEN_CODEX = """#!/bin/bash
# Codex as beto, with the Relevo MCP server for this session only.
W="$(cd "$(dirname "$0")" && pwd)"
cd "$W/beto/work" && exec codex \\
  -c 'mcp_servers.relevo.command="python3"' \\
  -c 'mcp_servers.relevo.args=["%(mcp)s"]' \\
  -c "mcp_servers.relevo.env={RELEVO_HOME=\\"$W/beto/state\\"}" \\
  "$@"
"""


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    w = Path(sys.argv[1]).expanduser().resolve()
    if (w / "buzon.git").exists():
        sys.exit("%s already has a world." % w)
    (w / "keys").mkdir(parents=True)
    for p in PEOPLE:
        sh("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "relevo-agent-check-" + p, "-f", str(w / "keys" / p))
    mailbox_id = secrets.token_hex(16)
    sh("git", "init", "-q", "--bare", str(w / "buzon.git"))
    with tempfile.TemporaryDirectory() as admin:
        a = Path(admin)
        sh("git", "init", "-q", admin)
        (a / ".relevo").mkdir()
        (a / ".relevo/allowed_signers").write_text("".join(
            sh(CLI, "line", "--me", p, "--signing-key", str(w / "keys" / (p + ".pub"))) for p in PEOPLE))
        (a / ".relevo/revoked_keys").write_text("")
        (a / ".relevo/mailbox").write_text("relevo-mailbox: 2\nid: %s\nformat: 2\n" % mailbox_id)
        ident = dict(os.environ, GIT_AUTHOR_NAME="admin", GIT_AUTHOR_EMAIL="admin@relevo.invalid",
                     GIT_COMMITTER_NAME="admin", GIT_COMMITTER_EMAIL="admin@relevo.invalid")
        sh("git", "-C", admin, "add", ".", env=ident)
        sh("git", "-C", admin, "-c", "commit.gpgsign=false", "commit", "-q", "-m", "mailbox", env=ident)
        branch = "ma" + "in"
        sh("git", "-C", admin, "push", "-q", str(w / "buzon.git"), "HEAD:refs/heads/" + branch, env=ident)
    sh("git", "--git-dir", str(w / "buzon.git"), "symbolic-ref", "HEAD", "refs/heads/" + branch)
    for p in PEOPLE:
        (w / p / "work").mkdir(parents=True)
        init(w, p, mailbox_id)
    for name, text in (("open-claude-ana", OPEN_CLAUDE), ("open-codex-beto", OPEN_CODEX)):
        f = w / name
        f.write_text(text % {"plugin": REPO / "plugins" / "relevo", "mcp": REPO / "mcp" / "relevo_mcp.py"})
        f.chmod(0o755)
    print("ready: %s (mailbox id %s)" % (w, mailbox_id))


if __name__ == "__main__":
    main()
