# Replies go back to the session that asked

> **Status: implemented in 0.5, in the Claude Code plugin and the MCP server; 0.6 tells every
> session you use, and its agent. Waking the session that asked is proposed, not implemented.**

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
| Claude Code | `CLAUDE_CODE_SESSION_ID`, which Claude Code sets for the commands a session runs (the same id its hooks get). The MCP server, when Claude Code starts it, uses the same id |
| Codex, Cursor, any other MCP host | the MCP server's own id (`mcp-…`, one server per agent session), passed as `RELEVO_SESSION` |
| A terminal | none |

The record also keeps the time and the first words of what was sent (60 characters, on one
line, cleaned), so the person can recognise which question a reply answers. Those words are
shown to the person only, never to the model: a message can start by quoting someone else. This stays on
the computer: it is not in the message. It is written before the push, so a fast reply never
finds it missing, and a damaged record is ignored. Records go after 60 days.

**3. A reply is held for the session that asked.** When a verified message carries `re: X`,
`X` is in `sent.json`, and the reply comes from the person `X` was sent to:

| Where it is checked | What happens |
|---|---|
| In the session that asked (its hook, or its MCP inbox) | Delivered as usual. After the message, a line in the client's words: "bob says this answers your message …, which you sent from this session". The person sees "marked as a reply to what this session sent". |
| In another Claude Code session, while that session may still be open | Not delivered there. Each session the person types in says so once (since 0.6; before, only the first one did). The person sees: a message from bob that says it answers what you asked from `billing` at 15:01 ("Beto, ¿la tabla de facturas…"): waiting there. Claude is told who answered, from which folder and when the question was sent, never the reply's text nor the question's words (they may quote someone else), and asks whether to read it here with `/relevo:inbox` or leave it for that session. If a long message leaves no room for that note within the 8000 characters, the note goes first and the message comes on the next prompt; a message waits like that only once, and not when more than 5 are waiting (then the note comes on the next prompt). |
| Anywhere, once that session is gone | Delivered, with the same line, saying from which session and folder the question was sent. |
| `/relevo:inbox`, or `relevo_inbox` through MCP | Always shows it: the person asked to read. The same line says where it belongs. |

A session "may still be open" while its hooks ran in the last 2 hours (or it sent `X` in
that time) and it has not ended (the plugin's `SessionEnd` hook records that; it waits up
to 3 seconds for another hook to finish). A reply is held at most 30 minutes, and never
into the last 30 minutes before it expires, so it can't expire unseen. These limits only
decide where a message appears first; after them, nothing is held. Held replies don't use
up the 5 messages a prompt can show: the ones for this session still arrive.

`re` is the sender's claim. Bob can put the id of any message Alice sent him: the most
that does is choose which of Alice's sessions shows his message first. That is why the
client says "bob says this answers", never "this answers".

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
- **Deliver to a session without hooks.** A reply held for a Codex or Cursor session (an
  `mcp-…` id) waits there until that agent calls `relevo_inbox` or the 30 minutes pass;
  Claude Code sessions of the same person only tell the person where it waits.
- **Always learn that a session ended.** If another hook holds the lock for more than 3
  seconds when a session closes, its end is not recorded; the hold then ends by the time
  limits above.
- **Route when many messages wait at once.** With more than 5 waiting, the rest go to
  `/relevo:inbox` before they are verified (as since 0.4), replies included: they are not
  held or announced; `/relevo:inbox` shows them with the line saying what they answer.
- **Announce forever.** One held reply is announced in at most 200 sessions, and at most 200
  held replies are tracked; past that, the oldest are forgotten, and may be held and
  announced again.
- **Threads.** `re` points to one message; there is no thread id and no history view.
- **Hide anything.** Every session of the same person can read every message with
  `/relevo:inbox`; holding is about where a message appears first, not about who may read
  it.
