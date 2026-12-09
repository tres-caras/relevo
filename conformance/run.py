#!/usr/bin/env python3
"""Run the reader test vectors against an implementation.

    python3 conformance/run.py -- <reader command...>

For each vector the runner calls `<reader command...> <vector.json>`. The reader prints one
JSON object on stdout:

    {"halt": false,
     "messages": {"<name>.md": {"outcome": "accepted", "reason": null, "body": "..."}, ...}}

`halt` is true when the reader delivers nothing at all (section 5 of docs/protocol.md lists
when). `messages` has one entry per .md file (or badly named file) under msg/<me>/, keyed by
its path relative to that folder. `body` is the cleaned body, for accepted messages only.
See conformance/README.md for outcomes and reason codes.
"""
import json
import subprocess
import sys
from pathlib import Path

VECTORS = Path(__file__).resolve().parent / "vectors"


def main():
    argv = sys.argv[1:]
    if argv and argv[0] == "--":
        argv = argv[1:]
    if not argv:
        sys.exit(__doc__)
    failures, total = 0, 0
    for path in sorted(VECTORS.glob("*.json")):
        v = json.loads(path.read_text())
        total += 1
        p = subprocess.run(argv + [str(path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
        try:
            got = json.loads(p.stdout.decode())
        except Exception:
            failures += 1
            print("FAIL %s: reader printed no JSON (exit %d): %s" % (path.stem, p.returncode,
                                                                       p.stderr.decode()[-400:]))
            continue
        exp = v["expect"]
        problems = []
        if p.returncode != 0:
            problems.append("reader exited with %d" % p.returncode)
        if not isinstance(got, dict) or not isinstance(got.get("halt"), bool) \
                or not isinstance(got.get("messages"), dict):
            problems.append("answer must be an object with a boolean halt and a messages object")
            got = {"halt": None, "messages": {}}
        elif got["halt"] and got["messages"]:
            problems.append("a reader that halts reports no messages")
        if bool(got.get("halt")) != exp["halt"]:
            problems.append("halt: expected %s, got %s" % (exp["halt"], got.get("halt")))
        if not exp["halt"]:
            gm = got.get("messages", {})
            for name, e in exp["messages"].items():
                g = gm.get(name)
                if g is None:
                    problems.append("%s: missing" % name)
                    continue
                if g.get("outcome") != e["outcome"] or g.get("reason") != e["reason"]:
                    problems.append("%s: expected %s/%s, got %s/%s" % (
                        name, e["outcome"], e["reason"], g.get("outcome"), g.get("reason")))
                if "body" in e and g.get("body") != e["body"]:
                    problems.append("%s: body differs: %r" % (name, g.get("body")))
            for name in gm:
                if name not in exp["messages"]:
                    problems.append("%s: unexpected entry" % name)
        if problems:
            failures += 1
            print("FAIL %s" % path.stem)
            for pr in problems:
                print("     " + pr)
        else:
            print("ok   %s" % path.stem)
    print("\n%d/%d vectors passed" % (total - failures, total))
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
