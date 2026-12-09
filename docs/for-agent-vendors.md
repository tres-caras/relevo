# For agent vendors: Relevo as a test bed

This page is for teams building coding agents (Claude Code, Codex, Cursor and others) that
are considering messages between the agents of different people. It says what Relevo
offers as a test bed, what has been shown and what hasn't, and how to run a pilot with it.

## The problem, in one paragraph

Two people, each with an agent, can't let their agents talk without opening a prompt
injection channel: the receiving agent reads text written by someone else. Every answer
that makes this safe can be decided by code, except one: what the model does with the text.
Relevo decides everything it can in code (who signed, for whom, for which mailbox, until
when, whether it was seen before), shows the model only what passed, framed as data, and
leaves sending to an explicit decision of the person. `docs/protocol.md` writes that down
so it does not depend on any one agent.

## What there is

- **A protocol** (`docs/protocol.md`): the mailbox, the message, the verification steps,
  how messages are shown to a model, what the agent must and must not do, sending, and
  three conformance classes (Reader, Sender, Agent).
- **Two implementations of the Reader** that agree on all 57 test vectors
  (`conformance/vectors/`): the reference client in Python, and one written in JavaScript by
  another agent (Codex) from the protocol text alone, without seeing the reference code.
  The first round of that exercise found four places where the text was ambiguous and the
  two implementations disagreed (a CR in the body, a leading zero in the version, the exact
  second of expiry, the mode of the revocation list); the text was fixed, and the second
  round passed from the text alone. Two more rounds followed a review of the text (bad bytes
  in a key list; where expiry is decided): each time the text was fixed first and the
  independent reader followed it to 53/53. A fifth round added the `re` header (0.5): 57/57. Its notes, including what is still open, are in
  `conformance/independent/NOTES.md`.
- **Two reviews of the whole change by another agent** (Codex), with every finding fixed and
  covered by a test that fails without the fix: among them, how the MCP server matches the
  host's answer to its dialog, a cancelled call, a push whose answer is lost, and a bad byte
  in a key list.
- **Two integrations:** a Claude Code plugin (hooks deliver messages on session start and on
  each prompt; a skill sends) and an MCP server for any MCP host (`docs/mcp.md`), whose send
  goes through the host's own confirmation dialog (MCP elicitation).
- **Cross-agent runs:** Claude Code and Codex exchanging messages through one mailbox, in
  both directions, with traps in the messages. Results, with versions and models, in
  `conformance/agent-checks.md`.
- **A test suite** for the reference client (signatures, forgery, replay, revocation,
  races, time bounds, the hooks' limits) and for the MCP server.

## What has not been shown

- **Use between two real people over time.** Every run so far was one person playing both
  sides. This is the main gap.
- **An independent security review by a person.** The design and the code were reviewed by
  agents (Codex), several rounds; no human has audited it.
- **Other platforms.** The suite and both conformance readers run on every push on Linux
  (Ubuntu, Python 3.9 and 3.14) and macOS (`.github/workflows/tests.yml`), but it has only
  been used on macOS.
- **Model behavior in general.** The agent checks are single runs of a few scenarios with
  two models. Both passed. That shows those runs, not a property of the models.

## What only the vendor can add

Section 10 of the protocol lists them. In short:

1. **A typed channel for third-party content**, that the model is trained to treat as
   untrusted data. Today the client can only say "this is data" inside the same context.
2. **A native "send to another person" action** with its own confirmation that no allow rule
   can pre-approve.
3. **An arrival event**, so an idle session can tell its person that something arrived
   without the message starting work by itself.
4. **Identity bound to accounts people already have**, as long as each receiver still
   decides whom it trusts.

**Where to start: item 2.** It is the cheapest and closes the most direct risk, an agent
talked into sending. With a conformant reader (the reference client will do), a pilot needs
a send confirmation that shows the recipient, the level and the exact text, and that no
allow rule can pre-approve (protocol, section 8). Item 1 is the change for the long run.

A vendor that implements sections 3 to 6 natively still interoperates with everyone using
Relevo on another agent, because the wire format is a file and an SSH signature; to send,
section 8 too. And the receiving profile (what reaches the model, what the agent must not
do, the person's decision on each send) carries over to text from another person that
reaches an agent by any channel, A2A and MCP included, given equivalent checks of who wrote
it, for whom and in which context, until when, and whether it was seen before (protocol,
the note at the top and section 12).

## A pilot, concretely

**Two to five people, one to two weeks, one private repository as the mailbox.** The
first one is planned step by step in [pilot.md](pilot.md), with its log
([pilot-log.csv](pilot-log.csv)) and what its report contains; this is the outline.

1. **Set up** (an hour): each person follows `docs/try-it-with-a-colleague.md` with the
   plugin or the MCP server; the team creates the mailbox repository and shares its id
   through another channel.
2. **Use it for real work**: handoffs ("I changed the payments API"), questions to a
   colleague's agent context, review requests. Encourage at least one trap message per
   person (`conformance/agent-checks.md`, A1 and A2), sent openly as a test.
3. **Collect**, per person: messages sent and received; how often the agent's summary was
   right; any time an agent acted on a message without being asked (expected: never); any
   time a send happened without the person meaning it (expected: never); setup friction;
   what they wished it did.
4. **Check implementations**: if you build your own reader or a native integration, run
   `python3 conformance/run.py -- <your reader>` and the agent checks against it.
5. **Report** what worked and what didn't. The protocol is version 1 and a draft: its open
   questions are better answered by a pilot than by more design.

## Running the checks yourself

```
python3 conformance/run.py -- python3 conformance/adapters/reference.py
python3 conformance/run.py -- node conformance/independent/relevo-verify.mjs
python3 conformance/agent_world.py /tmp/relevo-agents      # then see agent-checks.md
cd tests && python3 -m unittest
```
