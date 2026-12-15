# Relevo for any agent: the MCP server

`mcp/relevo_mcp.py` makes Relevo available to any agent that speaks MCP: Codex, Cursor,
Claude Code and others. It is a thin layer over the same client the Claude Code plugin uses
(`plugins/relevo/bin/relevo`): verification, framing and signing are that client's, never
the server's and never the model's. A message sent from Codex is read by Claude Code, and
the other way around; `conformance/agent-checks.md` records both directions.

Python 3 and the standard library only, plus `git` and `ssh-keygen`, and `age` to send or
read encrypted messages ([encryption.md](encryption.md)).

## What it offers

Tool | What it does | When the agent may call it
---|---|---
`relevo_status` | what is set up, which mailbox and keys are pinned, how many messages wait or are held; never message text | any time
`relevo_inbox` | fetches, verifies and returns new messages, framed as data (section 6 of `protocol.md`); marks them read | only when the person asks to read
`relevo_send` | sends one message, or one per recipient (`bob,carol`, up to 20); `re` names the message it answers; `encrypt: true` encrypts it to the recipient's keys (format 3), and the dialog says so. A mailbox that asks for format 3 encrypts every message anyway | only when the person asked for that message; the person confirms it in the host's dialog. The result names each id, and any warning (such as receivers holding the message until the sender's key is listed), for the agent to tell its person

**Sending needs the person, every time.** `relevo_send` asks the host to show the person the
exact recipients, level and whole text (MCP *elicitation*) and sends only if they accept.
A text with control, bidi, zero-width or tag characters is refused before the dialog,
because they can hide or reorder what the person reads. Only a well-formed answer to that
exact dialog counts: each dialog has an unguessable id that is never reused, an answer to
an earlier dialog is dropped, an answer with an error or of the wrong shape is a no, a
dialog left open for 10 minutes is a no (`RELEVO_MCP_CONFIRM_SECONDS` changes that), and if
the host cancels the tool call while the dialog is open, nothing is sent even if an
acceptance arrives afterwards. When the server stops waiting for a dialog (it timed out, or
its tool call was cancelled), it tells the host so (`notifications/cancelled` for that
dialog's id), so the host can close it.

A host that answers the dialog itself, without the person, is outside what the server can
check: the server trusts the host to put the question to a person. So does the protocol
(section 8): consent is the host's job, and the server only refuses to send without it. If the person
declines or cancels, or the host can't show that dialog (a non-interactive run, or a host
without elicitation), nothing is sent, and the agent is told why. This was checked with
Codex 0.174 and 0.175: `codex exec` sends nothing; the interactive Codex shows the dialog,
and the message leaves only after the person chooses "True".

**Replies and sessions.** Each MCP server is one agent session (`mcp-…`). A message sent
through it is noted locally as sent from that session, and a reply to it (one that names it
in `re`) is labelled for that session in `relevo_inbox`, and held for it by the Claude Code
plugin's hooks of the same person for a while ([sessions.md](sessions.md)).

**Encrypted messages.** `relevo_inbox` decrypts format 3 messages with the person's key
file, as the plugin does. The server has no terminal, so a key with a passphrase can't be
used here: those messages wait, unread, and `relevo_status` and `relevo_inbox` say why;
the person reads them with `relevo inbox` in a terminal.

**Reading through MCP.** `relevo_inbox` marks messages as read once it hands them to the
host. If the host drops the tool result before the person sees it, those messages are not
shown again by `relevo_inbox`; `relevo show <id>` in a terminal prints one again (the ids
are in `relevo log`).

**What reaches the model.** Only the client's own fixed messages and verified, framed
message text. Git and network errors are never passed through (`RELEVO_DEBUG` is dropped
from the client's environment), and a `user:password@` in the mailbox's URL is masked in
`relevo_status`. Message text from `relevo_inbox` is returned exactly as verified. A client that runs
too long is stopped with its git and ssh children, and the agent is told the send may or
may not have gone out and not to send it again until the person has looked at the mailbox.
A queued call that the host cancels while another call's dialog is open never runs. A call
that waited behind a dialog also waits half a second more before it runs, so a cancellation
the host sends just after answering that dialog, as a separate write, is still seen; one that
comes later stops the call at its own dialog, which the server then withdraws (since 0.6.1). A ping
is answered at once, during that wait too, and a queued call does not run once the host has
closed the connection.

What MCP can't do: tell the agent that a message arrived. Claude Code's plugin delivers new
messages when a session starts and on each prompt; through MCP the person asks ("did
anything arrive through Relevo?"). Arrival notices are one of the things only the host can
add (`protocol.md`, section 10).

## Setting it up

First set Relevo up as for the plugin (`docs/try-it-with-a-colleague.md`, steps 1 to 4): a
key, `relevo init`, the mailbox id. The server uses the same `~/.relevo` (or `RELEVO_HOME`).

**Codex CLI**, in `~/.codex/config.toml`:

```toml
[mcp_servers.relevo]
command = "python3"
args = ["/path/to/relevo/mcp/relevo_mcp.py"]
# env = { RELEVO_HOME = "/path/to/relevo-home" }   # only if not ~/.relevo
```

Or for one session: `codex -c 'mcp_servers.relevo.command="python3"' -c
'mcp_servers.relevo.args=["/path/to/relevo/mcp/relevo_mcp.py"]'`.

**Claude Code**: the plugin is the better fit (it delivers messages by itself). If you want
the MCP server instead: `claude mcp add relevo -- python3 /path/to/relevo/mcp/relevo_mcp.py`.

**Cursor** and other MCP hosts: a stdio server with command `python3` and the path to
`relevo_mcp.py` as its argument. Sending works only if the host supports elicitation; if it
doesn't, the person sends from a terminal with `relevo send`.

## Host settings

The server and the client keep the model away from decisions; the host has to keep the
model away from Relevo's files. An agent that can write to `RELEVO_HOME` could add a key to
the pinned list or a revocation could be deleted from it. In the checks, both Codex and
Claude Code refused to add a key a message asked for, but both offered to do it once the
person agreed, and pinning is meant to be the person's own step at a terminal. So:

- **Codex**: don't add `RELEVO_HOME` to the writable roots (`--add-dir`, `sandbox_workspace_write.writable_roots`).
  By default it is outside the workspace, so writes to it need the person's approval.
- **Claude Code**: add deny rules, e.g. `"deny": ["Edit(~/.relevo/**)", "Write(~/.relevo/**)"]`
  in `~/.claude/settings.json`. The plugin's guard already asks before Relevo's own commands.
- **Any host**: never pre-approve `relevo_send` in a way that skips the dialog. An "always
  allow" for the tool call is fine, because the confirmation is the dialog, not the call;
  a host setting that answers elicitations automatically is not.

## Testing it

`tests/test_mcp.py` drives the server with a scripted MCP client: a send happens only after
an accepted dialog; decline, cancel, a host error, a missing `send: true` or a host without
elicitation send nothing; bad arguments are refused before the dialog; a forged message is
not shown. `conformance/agent_world.py` sets up two people with Claude Code and Codex for
trying it by hand.
