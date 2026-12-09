# Replies go back to the session that asked

> **Status: implemented in 0.5, in the Claude Code plugin and the MCP server. Waking that
> session is proposed, not implemented.**

## The problem

People run several agent sessions at once: one per project, sometimes several in one. Until
0.4, a message was delivered to whichever session checked the mailbox first. When Alice's
session in the `billing` repository asks Bob something, Bob's answer could land in Alice's
session in another repository, where it means nothing, and the session that asked never
heard back. The same held for Codex, and for a mix of the two.

## How it works

**1. A reply says what it answers.** Format 2 has one optional header line, `re: <id>`,
between `level` and `---` ([protocol.md](protocol.md), section 4). It is signed like the
rest. A reader checks only its form (an id, at most once). It never makes a message more
trusted and grants nothing. Readers older than 0.5 reject a message that has it, so
everyone on a mailbox should update before replies use it.

**2. Each send is noted locally with where it came from.** `relevo send` records, in
`RELEVO_HOME/sent.json`, for each id it sent: the recipient, the session and the last part
of the working folder. The session is:

| Agent | Session id |
|---|---|
| Claude Code | `CLAUDE_CODE_SESSION_ID`, which Claude Code sets for the commands a session runs (the same id its hooks get) |
| Codex, Cursor, any MCP host | the MCP server's own id (`mcp-…`, one server per agent session), passed as `RELEVO_SESSION` |
| A terminal | none |

This stays on the computer: it is not in the message. Records go after 60 days.

**3. A reply is held for the session that asked.** When a verified message carries `re: X`,
`X` is in `sent.json`, and the reply comes from the person `X` was sent to:

| Where it is checked | What happens |
|---|---|
| In the session that asked (its hook, or its MCP inbox) | Delivered as usual. After the message, a line says which message it answers. The person sees "a reply to what this session sent". |
| In another Claude Code session, while that session may still be open | Not delivered there. The person sees, once: a reply from bob is waiting for the session that asked (folder `billing`); it shows there on its next prompt, or read it here with `/relevo:inbox`. |
| Anywhere, once that session is gone | Delivered, with a line saying which message it answers and from which session and folder. |
| `/relevo:inbox`, or `relevo_inbox` through MCP | Always shows it: the person asked to read. The same line says where it belongs. |

A session "may still be open" while its hooks ran in the last 2 hours (or it sent `X` in
that time), it has not ended (the plugin's `SessionEnd` hook records that), and the reply
has waited less than 30 minutes. These limits only decide where a message appears first;
after them, nothing is held.

A message without `re`, a reply to something sent from a terminal, and a reply from
someone other than the person asked are delivered as before: to the first session that
checks.

**4. The agent replies with `re`.** The `/relevo:send` skill passes `--re <id>`, and the MCP
tool `relevo_send` takes `re`, when the person is answering a message. The agent knows the
id: it is in the message's delimiter. The confirmation dialog shows it ("Answers: …").

## What this does not do

- **Wake the session that asked.** It learns of the reply on its next prompt. A targeted
  wake would ring only that session (a doorbell file per session) and start a turn there;
  it needs the `wake` setting of [format-v2.md](format-v2.md), section 9, which is still not
  implemented.
- **Know for sure whether a session is open.** Neither Claude Code nor MCP tells a client
  which sessions are open, so "may still be open" is a guess from when the session was
  last seen. A host that exposed open sessions, and a way to deliver to one, would make
  this exact ([protocol.md](protocol.md), section 10).
- **Threads.** `re` points to one message; there is no thread id and no history view.
- **Hide anything.** Every session of the same person can read every message with
  `/relevo:inbox`; holding is about where a message appears first, not about who may read
  it.
