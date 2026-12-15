# Relevo format v2 and faster delivery

> **A design record.** To implement a reader or a sender of format 2, read
> [protocol.md](protocol.md). Format 3 (0.7.0) keeps this envelope and encrypts the rest:
> [encryption.md](encryption.md). Where this page says "a version above 2 is newer", a
> 0.7 reader means above 3. This document keeps how format 2 was decided (the options,
> the reviews and the proposals not built) and describes the reference client's doorbell.

**Status: reading, sending and the doorbell are implemented; the rest is proposed.**
Version 0.2.0 reads format 2 (sections 2 to 6), pins the mailbox id, and has the doorbell with
wake off (sections 7 and 8). Version 0.3.0 sends format 2 when the mailbox asks for it, with
the sender floor (section 5). Sections 12 and 13 say exactly what is in the code and where it
differs from this text. Still not implemented: the `poll` trigger and `wake` (section 9 lists
what has to be settled first). The
rules were corrected after a review by another agent (18 points, table in section 10), and
a later, independent review found the format v2 rules a sound basis to implement. The
feasibility tests for `wake` are in the appendix.

## Contents

1. Why
2. Mailbox id
3. Message file v2
4. Version rules
5. Transition
6. What the receiver remembers
7. Three receiver settings: content, wake, trigger
8. Triggers: the prompt, polling, the doorbell
9. Wake
10. Review: 18 points and what changed
11. Extension points
12. What 0.2.0 implements
13. What 0.3.0 adds: sending format 2

Appendix A. Feasibility on Claude Code 2.1.235 ·
Appendix B. Sources

## 1. Why

1. Bind each message to one mailbox. That closes README limit 10: today, a writer can replay
   a message signed for another mailbox.
2. Make authenticity depend on the file and its signature, not on git history, so the
   transport can be swapped later.
3. Stop looking for the one commit that added each file. That lookup is the slow part of
   every check.
4. Let an idle session learn that something arrived, without a server and without putting
   another person's text in a turn nobody started.

## 2. Mailbox id

A new mailbox gets `.relevo/mailbox`:

```
relevo-mailbox: 2
id: <32 lowercase hex characters, from 16 random bytes>
format: 1
```

`format` is the message format senders must use (section 5).

**Pinning.** Each receiver pins `id` in its own `config.json` (`mailbox_id`), in the same
terminal step that pins the signers:

- `relevo init --mailbox-id <id>` takes the id the person got from their team through
  another channel, the same way they check fingerprints. If the repository says
  something else, `init` refuses.
- For an existing v1 mailbox, the file arrives through a reviewed pull request. The person
  runs `relevo trust`, which shows the remote and the id and asks them to type the id they
  got through another channel.
- Without that comparison, the first pin is trust on first use. A writer who copies
  another mailbox's id before you pin it defeats the separation, so the comparison is part
  of the rule and the guide says so. Pull request review is a team practice; the receiver
  can't check that it happened.

**Check.** A message's `mailbox` header is compared with the local pin, never with the
file in the repository. If the local pin is missing or malformed, no v2 message is
delivered. v1 delivery is not affected.

**Changing the id.** A different id in the repository is a warning in `relevo status` and
`relevo trust`; it is never accepted on its own. Changing the pin is a separate command,
`relevo reset-mailbox-id`, which needs a terminal. It shows the old and new ids and what
changes, and asks the person to type the new id. Only the id changes:

- revocations stay (they only grow);
- seen ids, `min_format` and the sender's format floor stay.

`relevo init` keeps refusing to run over an existing setup.

## 3. Message file v2

Paths: `msg/<to>/<id>.md` and its signature `msg/<to>/<id>.sig`. They live in a new top
folder, so a v0.1 receiver, which reads only `inbox/<me>/`, never sees them and never
records them as rejected.

```
relevo: 2
mailbox: 7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e
from: alice
to: bob
id: 20261208T153000Z-1f2e3d4c5b6a7980
expires: 2026-12-15T15:30:00Z
created: 2026-12-08T15:30:00Z
level: suggest
---
Body text, UTF-8.
```

**The envelope is frozen.** Lines 1 to 6 are the envelope, the same in every format version
from 2 on: `relevo: <n>`, then `mailbox`, `from`, `to`, `id` and `expires`, in that order,
one per line. A version may add keys only after the envelope. A version that needs a
different envelope uses a new top folder (`msg3/`), which older clients don't read at all.

**Version 2.** After the envelope come exactly `created` and `level`, in that order, then
`---`, then the body. The key set is closed: an unknown key makes the message invalid.
Values, sizes, times and body cleaning are as in v1.

Since 0.5 one more line is allowed, at most once, between `level` and `---`: `re: <id>`,
the id of the message this one answers, matching the `id` pattern. Readers before 0.5
reject a message that has it. It is the sender's claim and grants nothing; clients use it
only to decide which session shows a reply first ([sessions.md](sessions.md),
[protocol.md](protocol.md), section 4).

**Signature.** `ssh-keygen -Y sign -n relevo-msg` over the exact bytes of the `.md` file.
The namespace is fixed forever; the version lives inside the signed bytes.

**Effective signer files.** A receiver builds two files from the same validated list:

- `effective_allowed_signers` with `namespaces="git"`, for commits;
- `effective_msg_signers` with `namespaces="relevo-msg"`, for v2 files.

Both start from the same entries: in both the pinned list and the mailbox's current list,
minus revoked keys. A key listed under two principals, in either list, is dropped before
the two lists are compared, as `parse_signers` does today. Principals are written
literally (the principal regex allows no patterns). The `namespaces` option in the
mailbox's own file is checked as today but never copied: the receiver writes the namespace
for each use itself. Without the second file, every v2 signature would fail against
today's `namespaces="git"` lines.

**Verification**, for each `msg/<me>/<name>.md` not decided yet:

1. Both the `.md` and the `.sig` are regular files (mode `100644`) within their size
   limits (16384 and 8192 bytes). Anything else is rejected.
2. The envelope parses strictly. `from` matches the principal regex before it is used
   anywhere.
3. Revoked keys are already out of `effective_msg_signers`. The revocation file is also
   passed explicitly, because git's revocation setting does not configure a standalone
   `ssh-keygen`:
   `ssh-keygen -Y verify -n relevo-msg -I <from> -f effective_msg_signers -r <revoked_keys>
   -s <id>.sig < <id>.md`. `-I <from>` means the key must be listed for that principal.
4. The fingerprint that signed is checked against Relevo's own revocation list, as in v1.
5. `to` equals the receiver, `mailbox` equals the pinned id, and the file sits at exactly
   `msg/<to>/<id>.md`. A copy anywhere else is rejected.
6. Time rules as in v1.

**Held, as in 0.1.1.** If step 3 fails, Relevo runs `ssh-keygen -Y check-novalidate -n
relevo-msg`. If that shows a valid signature by a key that is not an effective signer, the
message is held, keyed by that key's fingerprint. It is checked again only when that key
changes (it becomes effective or gets revoked).

**What stays the same.** The sticky revocation union, fail-closed on a missing or malformed
local list or an invalid line in the mailbox's list, and the pinned ∩ current rule.

**Commits.** v2 senders still sign the commit and put the `.md` and the `.sig` in one
commit, but delivery depends only on the file's signature. The v1 rules about the one commit
that adds a file do not apply to `msg/`.

## 4. Version rules

**The folder decides the parser.**

- `inbox/` is v1 only, and its files start with `---`.
- `msg/` is versioned: Relevo reads the first line to pick the parser.

Folder | First line | What happens
---|---|---
`inbox/` | anything | v1 rules, unchanged
`msg/` | `relevo: 2` | full v2 verification
`msg/` | `relevo: <n>`, n > 2 | the envelope check, below
`msg/` | anything else | rejected

**The envelope check, for a newer version.** Relevo checks the signature, as in steps 1
to 5, and the envelope fields: mailbox pin, recipient, path and expiry. If all pass, it
records `newer`, not `rejected`. The person sees a fixed notice with nothing from the
message: «N message(s) need a newer Relevo: update the plugin.» If any check fails, it is
an ordinary rejection. So a writer can't spam the update notice, and a message replayed
from another mailbox fails the pin. A `newer` record is checked again when the plugin
version, the trust inputs or the revocations change, and it is dropped at expiry.

**One budget.** Five messages per hook run across both folders, oldest first.

## 5. Transition

1. Release a client that reads v1 (`inbox/`) and v2 (`msg/`) and still sends v1.
2. When everyone has updated, the team sets `format: 2` in `.relevo/mailbox` through a
   reviewed pull request. From then on, senders send v2.
3. **Sender floor.** Each client keeps `sender_format` in its own config. When it sends, it
   rises to the `format` the mailbox asks for, if this client can send it, and it never
   goes down. If the mailbox later says
   `format: 1`, the sender keeps sending v2 and `relevo status` warns. An unknown `format`
   value stops sending, with «update Relevo». This protects senders only. A writer could
   still reset the file to get new unbound messages from clients that never saw `2`.
4. **Receiver floor.** Each receiver runs `relevo set min_format 2`, which needs a
   terminal, is local and only goes up. From then on, v1 messages are rejected for that
   receiver, and limit 10 is closed for them. Upgrading the client alone does not close
   replay: without `min_format 2`, a v1 message from another mailbox is still accepted
   until it expires, as today.
5. There is no automatic dual send, and no falling back to v1 when a v2 check fails.

## 6. What the receiver remembers

**Decisions follow their inputs.** Each decision record stores what it depended on:

- the path and the file modes;
- `sha256` of the `.md` and of the `.sig`;
- the pinned mailbox id;
- a digest of the effective signers and of the revocation list.

A record is reused only while those match. Any change to the bytes, the path or the pin is
a new decision, held messages included. So an invalid file placed first at a path can't get
that id rejected for good. The one exception is the 0.1.1 rule for held messages: when only
the trust inputs changed and the change doesn't touch the held message's own key, it stays
held without being checked again.

**Three states for a message that passed verification,** so reading stays the person's
step:

- **verified**: checked and waiting. Background work (the watcher, a ring with wake off)
  only ever reaches this state.
- **announced**: a notice named it. That stops further wakes for it; it doesn't stop the
  text from being shown.
- **read**: its text was written out and flushed (the hook in a turn the person started, or
  `/relevo:inbox`). Only this state stops the text from being shown again. An id is never
  shown twice.

**Expired and rejected records stay while their file is in the tree.** So an unchanged file
isn't checked again on every run. They are dropped when the file is gone. If a writer piles
up files, the oldest records go first once a cap (10,000 records) is reached. Losing one only
costs a check again later.

**Reinsertion after losing local state: accepted limitation.** If `state.json` is lost,
anyone with write access can delete the original pair and add it back, and it is accepted
again until it expires (at most 30 days). v1 rejected that when the history still showed
two touches. v2 gives that check up on purpose: it was the slow per-file history lookup,
and v1 was already replayable after a history rollback or a loss of local state. Seen ids
and expiry still stop replay in normal operation. Back up `RELEVO_HOME` if that matters to
you.

## 7. Three receiver settings: content, wake, trigger

All three are local settings, changed with `relevo set`, which needs a terminal. None of
them travels in a message, and none is chosen by the sender.

Setting | Values | Default | Controls
---|---|---|---
**Content** (`delivery`) | `full`, `notice` | `full` | what the hook puts in a turn the person started: the text, or only sender, level and id
**Wake** (`wake`) | `off`, `on` | `off` | whether Relevo may start a turn nobody typed
**Trigger** (`trigger`) | `prompt`, `poll`, `doorbell` | `prompt` | what makes Relevo look at the mailbox

Rules that connect them:

- **A turn started by wake shows only the notice,** even with content `full`. That applies
  to every automatic path in that turn, the normal hook included. The text waits for
  `/relevo:inbox`.
- **On 2.1.235 a hook can't reliably tell a woken turn from a typed one** (Appendix A,
  Q3). So, with wake on, every automatic path in that session shows only the notice, even
  in the person's own turns. The text waits for `/relevo:inbox`. This follows from the
  test, not from a preference. If Claude Code gives hooks a documented way to tell who
  started a turn, the person's own turns can go back to content `full`.
- **Wake off changes nothing.** Content works as it does today.
- **Wake needs a trigger that runs between prompts** (`poll` or `doorbell`). With `prompt`
  there is nothing to wake for, and `relevo status` says so.

**Who fetches, and when:**

Trigger | wake off | wake on
---|---|---
`prompt` | The hook on SessionStart and UserPromptSubmit, at most once every `poll_seconds` (60 s by default). This is today's behaviour. | Same as off: wake has nothing to do.
`poll` | A background watcher (section 8) runs `ls-remote` and fetches when the tip changes. It verifies and records the result, but marks nothing read and shows nothing. The next prompt delivers without waiting out `poll_seconds`. No turn starts. | The watcher does the same. When a new verified message for this person appears and the arming rules hold (section 9), it goes through the last step before a wake (section 9) and ends with exit 2 and the fixed notice.
`doorbell` | `relevo ring` updates `RELEVO_HOME/ring`. The `FileChanged` hook (below) fetches and verifies through the gate, and the next prompt delivers without waiting out `poll_seconds`. Without that hook, the next hook sees a ring newer than its last fetch and fetches at once. No turn starts. | The same `FileChanged` hook, run with `asyncRewake`, fetches and verifies. If the arming rules hold (section 9), it goes through the last step before a wake and exits 2 with the fixed notice. Nothing stays running between rings.

**One gate for every fetch.** Every fetch, whoever starts it (hook, watcher or ring), goes
through the same gate. The gate is a short transaction under `state.lock` that does not
wait for the lock. It reads and updates these fields of `state.json`:

- `fetch_reserved`: the fetch in flight, if any, with its holder's pid, its start and its
  deadline (the 13-second hard cut);
- `last_attempt`: when the last fetch started, whatever its outcome;
- `last_success`: when the last fetch that succeeded started;
- `last_ring_attempt`, for the doorbell minimum of 10 seconds between ring-triggered
  fetches;
- the failure count, for the backoff, which doubles from 30 seconds up to 10 minutes and is
  reset by a success.

**The fetch is reserved before the lock is released.** In one transaction the gate checks
that there is no live reservation, that the interval since `last_attempt` has passed (for a
ring, also the 10 seconds since `last_ring_attempt`) and that the backoff allows a fetch. If
so, it writes `fetch_reserved` and the attempt time, releases the lock and fetches. A second
session can't pass in between: it sees the reservation. A reservation past its deadline is
stale (its holder was killed), and the next gate may take it.

**Attempts and successes are recorded apart.** When the fetch ends, a second short
transaction clears the reservation and records the outcome. A success sets `last_success`
and resets the backoff; a failure counts toward the backoff. If that transaction can't get
the lock, the reservation goes stale at its deadline and the outcome is lost, which costs at
most one extra fetch. The rate limits count attempts, so a fetch that failed or is still
running uses up the interval. Only a success can serve a ring (section 8).

## 8. Triggers: the prompt, polling, the doorbell

### Polling

- Each cycle runs `git ls-remote <remote> refs/heads/<branch>` and compares the tip with
  `last_tip`. It fetches only when the tip changed, through the gate above.
- The interval is 30 seconds plus a random 0 to 15 seconds, never less than 30
  (`poll_seconds` for the watcher has a floor of 30). The jitter spreads load and keeps the
  traffic from looking like a fixed beacon. It does not cap cost; the gate and the work
  bounds do.
- With a hardware key that needs a touch, or any SSH setup that would prompt, the watcher's
  git calls run with `GIT_TERMINAL_PROMPT=0`, `SSH_ASKPASS` unset and
  `ssh -o BatchMode=yes`. A check that would need a touch or a password fails without
  asking. The watcher then stops for that session and `relevo status` says why; it doesn't
  retry in a loop. The person's own prompts still fetch as they do today.
- `relevo status` shows the trigger, the interval, the last `ls-remote` and fetch, and the
  backoff state.
- While the laptop sleeps, nothing runs. After waking, the next cycle (or the next prompt)
  catches up.
- Cost: `ls-remote` with git protocol v2 asks only for the one ref, so each check is small.
  Over SSH, most of the time per check is the connection; SSH connection sharing
  (`ControlMaster`/`ControlPersist`) cuts that, and it is the person's SSH config, not
  Relevo's. GitLab.com documents a limit of 600 git operations per minute per user and
  project, far above one every 30 seconds. Numbers about connection cost and EDR alerts on
  periodic traffic come from blog posts, not official documentation (Appendix B).

### The doorbell

The doorbell is a way to say «look now». It is a transport extension point, not a message
channel.

- **It carries nothing trusted.** No text, no sender, no count. When it rings, Relevo
  fetches and verifies exactly as for a poll. A fake or repeated ring costs at most one
  successful fetch, through the gate; failed attempts fall under the backoff.
- **It can't ring too often.** There is a 10-second minimum between fetches it triggers.
  Rings that arrive close together collapse into one: only the ring file's mtime counts.
  When a fetch fails, the backoff above applies.
- **A ring that meets a closed gate isn't lost.**
  - **Pending is derived, not stored.** A ring is pending while the ring file's mtime is
    later than `last_success`, the start of the last successful fetch. Nothing is written
    when a ring arrives, so a busy lock can't drop one.
  - **What serves a ring.** Only a successful fetch that started after the ring. A fetch
    already in flight when the ring arrived doesn't count, and a tie counts as not served.
  - **The waiter.** The `FileChanged` hook runs in the background. While a ring is pending,
    it waits for the gate to open (the 10-second minimum or the backoff) and tries again.
    It stops when the ring is served, when its own deadline passes (15 minutes), or when
    its parent Claude Code process is gone: a plain background hook can outlive its session
    (Appendix A, Q1c).
  - **One waiter per session,** held as an exclusive lock on a file named after the session
    id, not as a pid record: when a waiter dies, the system releases its lock. A ring that
    finds the lock taken exits at once; the waiter reads the new mtime. After releasing the
    lock, the waiter checks once more and takes the lock again if a ring is pending, so a
    ring that arrives just as it finishes is still served. The gate keeps the waiters of
    several sessions from fetching at the same time.
  - **If the waiter gives up,** the ring stays pending, and the next hook that passes the
    gate serves it: a prompt, or a poll.
- **Where it comes from is local config.** The person sets up whatever rings it. It never
  comes from the repository or a message, and no remote data picks an adapter.
- **Relevo opens no port and accepts no connection.** The local interface is the file
  `RELEVO_HOME/ring`, and `relevo ring`, which only updates that file. Anything that can
  write a file in your home directory can ring.
- **How a session notices a ring.** Relevo's `SessionStart` hook returns
  `watchPaths: [RELEVO_HOME/ring]`. Claude Code then runs Relevo's `FileChanged` hook when
  the file changes. In the tests, an `asyncRewake` `FileChanged` hook on a path named that
  way woke an idle session (Appendix A, Q6). Every open session with the plugin gets the
  event, so only the session that owns the wake lease may exit 2; the others only fetch.
- **The bridge is outside Relevo.** It connects your git server to your laptop. Two
  examples: a loop on the laptop that runs `ssh <your-git-server> <wait-for-push>`, a command on your
  own server that blocks until the next push (a long poll against a server you run), then
  `relevo ring`, then loops; or an internal tool that already pushes events to laptops.
- **A GitHub or GitLab webhook can't reach a laptop directly.** It needs an endpoint the
  internet can reach. For a laptop behind NAT, that means a relay (a hosted forwarder or
  your own server), which is exactly what Relevo avoids running. With a relay you already
  trust, its local client can run `relevo ring`.
- **Wake off:** the doorbell only brings the fetch forward. The next prompt doesn't wait out
  the 60-second throttle, and no turn starts.
- **Wake on:** a ring takes the same path as a new tip seen by polling.

### Bounds on work a writer can cause

Anyone with write access, even without a valid key, can change the tip often, add many
files or grow the history. Jitter caps none of that. These do:

- Fetches go through the gate (section 7): one at a time across sessions, reserved before
  the lock is released; at most one attempt per poll interval and one per 10 seconds from
  rings, with backoff on failure.
- Each check has the hook's time bounds: an 11-second soft budget and a 13-second hard cut.
  The cut applies to every subprocess, `git` and `ssh-keygen` alike, and kills each one's
  whole process group. Files not verified wait for the next check, as in 0.1.1. Output read
  from a subprocess (a tree listing, a blob) is read with a size cap; past the cap, the
  check stops.
- Each check starts at most 200 new candidate files. A file that keeps failing gets at most
  2 seconds and only on a new fetch (`trouble`, as in 0.1.1).
- **Storage.** git has no client-side limit on how much one fetch downloads. So while a
  fetch runs, Relevo watches the size of `mailbox.git` and its temporary pack files, and
  kills the fetch's process group when they pass a local limit (512 MB by default). After
  that, the watcher stops and delivery stops. The person sees why in `relevo status` and
  decides what to do. Relevo deletes nothing on its own.

## 9. Wake

Off by default. `relevo set wake on`, which needs a terminal, turns it on for that person
on that machine.

### How it would work

- **The watcher is a hook.** With the `poll` trigger, `Stop` runs `relevo watch` as a hook
  with `asyncRewake: true` (Appendix A, Q1a). With `doorbell`, the `FileChanged` hook on
  `RELEVO_HOME/ring` runs the same check with `asyncRewake: true` (Q6), so no process stays
  running between rings. Either way it runs in the background. When it exits with code 2,
  Claude Code wakes the session and shows its stderr to Claude.
- **It doesn't run in `-p`.** There, async hooks are killed when the session ends (Q5), and
  a run in `-p` has no person to tell.
- **The notice arrives wrapped.** Claude sees it inside
  `<task-notification><summary>Stop hook feedback</summary>…` as a "Stop hook blocking error
  from command …", followed by the notice. That wrapper comes from Claude Code, so the notice
  has to read correctly inside it.
- **The notice is fixed.** The watcher prints:
  `Relevo: 1 new message from alice (suggest). Tell your user. They can read it with /relevo:inbox. [wake 3f9a1c0b]`
  The bracket holds a random nonce (arming rule 3).
  - Sender names come only from verified signers.
  - **It never includes the body.** A turn nobody started sees no text from another person.

### Arming rules

The watcher arms only when all of these hold:

1. `wake` is `on` and the trigger is `poll` or `doorbell`.
2. **The mode allows it.** The `Stop` input's `permission_mode` is exactly `default` or
   `plan`. It does not arm when the field is missing or unknown, or for `acceptEdits`,
   `auto`, `dontAsk` or `bypassPermissions`:
   - `auto` can approve actions on its own;
   - `acceptEdits` allows edits;
   - `dontAsk` still runs pre-approved tools;
   - in `bypassPermissions` nobody approves anything.

   Even `default` can have broad allow rules; see the residual risk below. A mode can also
   change inside a turn. In `-p`, `auto` fell back to `default` on its own. In `plan`, the
   person approving a plan switches the session to `acceptEdits` (Appendix A, Q4a and
   Q4b). So the rule reads the `Stop` of each turn, not the mode the turn started in.
3. **The mode is checked again.** Each `Stop` and `UserPromptSubmit` compares
   `permission_mode` with the one the lease recorded. A different one cancels the watcher.
   SessionStart doesn't carry `permission_mode` (Appendix A, Q4), so it can't arm one.
   - **The gap.** A change made while the session sits idle (Shift+Tab) runs no hook
     (Q4b). A watcher armed in `default` can still fire after the person switched to
     another mode.
   - **What closes it: a veto that fails closed.** The woken turn fires `UserPromptSubmit`
     with the wrapped notice as its prompt and the current `permission_mode` (Q3a).
     Relevo's hook on that event looks for its wake marker, `[wake <nonce>]`. When the
     marker is there, the hook decides before it renews or cancels the lease, and it
     returns `decision: "block"` (the turn never reaches the model) unless all of these
     hold:
     - the input's `permission_mode` is `default` or `plan`; a missing or unknown one
       blocks;
     - it gets `state.lock` within 2 seconds and can read and parse the state;
     - `state.json` holds this nonce as the session's outstanding wake, written under the
       lease generation that is current now.

     The mode check reads no state, so a busy lock or a broken `state.json` can't let a
     woken turn through in the wrong mode. When it can write, the hook clears the nonce,
     whether it allowed the turn or blocked it. A person who types the marker is blocked,
     which is the safe direction.
   - **The nonce lasts until it is consumed.** The final transaction (below) writes it to
     `state.json` with the session id and the lease generation. It stays outstanding until
     the woken turn's hook clears it, or until the lease it was written under ends
     (`SessionEnd`, a cancellation, a stale lease being replaced). A nonce from an older
     generation no longer counts, so nothing has to be cleared then, and a woken turn that
     arrives after the lease ended is blocked. While a
     nonce is outstanding, no new wake is authorized. So if the marker never reaches
     `UserPromptSubmit` (a delivery during a turn, below), or the hook couldn't write, that
     session gets that one wake and no more.
   - **A blocked wake still costs budget,** and its messages stay verified for
     `/relevo:inbox`.
   - **What the nonce is for.** It lets Relevo recognise its own wake, only to restrict it.
     A turn with the nonce never counts as the person's and never gets message text. A turn
     without it isn't assumed to be the person's either (rule in section 7).
   - **Tested on 2.1.235** with a stand-in hook (Appendix A, Q8): the blocked woken turn
     never reached the model, and the person saw that it was blocked. It still has to be
     tested with Relevo itself (release conditions below).
4. The context is supported: the hook environment says `CLAUDE_CODE_ENTRYPOINT=cli`. In
   `-p` it said `sdk-cli` (Appendix A, Q7). The variable isn't documented, so any other value,
   or none, means it doesn't arm. If it changes, wake stops arming, which is the safe
   direction.
5. The session's wake budget has room (below).

### Announced is not read

- **Announced ids.** The watcher marks an id announced (section 6) in the final
  transaction, before it exits with 2. It wakes only for verified ids that are not
  announced yet; their text stays available to `/relevo:inbox`. Without this, one pending
  message plus a writer moving the tip would wake Claude after every `Stop`.
- **Cooldown.** At least 10 minutes between two wakes of the same session. Messages that
  arrive in between collapse into one notice.
- **Wake budget.** At most 3 wakes per session, counted by session id. Nothing refills it
  inside a session; a new session starts with a fresh one. The count and the cooldown start
  live in `state.json`, keyed by session id and apart from the lease, so a mode change or a
  replaced lease doesn't reset them. They're kept for 7 days after the session's last hook. Reading the inbox doesn't
  refill it: `/relevo:inbox` runs the ordinary `relevo inbox`, which Claude can also run
  (the guard can be got around), so nothing would prove the person did it. A trusted signer
  who sends a steady stream can't keep Claude busy. Whether to add a refill the person
  controls is open (below).

### The lease, and its lifecycle

- **The lease belongs to the session, not to a hook.**
  - **What it holds.** `watch.lease` records the session id, the pid of that session's
    Claude Code process, a generation number, the permission mode, when it was last
    renewed, and whether that session's last hook was `UserPromptSubmit` or `Stop`. It is
    written only under `state.lock`, in short transactions.
  - **Renewal.** Every `UserPromptSubmit` and `Stop` of that session renews it, and so does
    the polling watcher on each cycle.
  - **When it's stale.** When that Claude Code process is gone, or the lease hasn't been
    renewed within its expiry (12 hours). A stale lease can be replaced.
  - **Doorbell sessions have no process between rings** (the waiter exits once its ring is
    served and any wake is decided), so for them the lease is the whole record of who owns
    wake.
- **One owner.** Only the session named in the lease can wake: a `FileChanged` hook in any
  other session fetches but never exits 2. A `Stop` from another session doesn't take over
  a live lease.
- **Cancelling is scoped to the owner.** `SessionEnd`, or a mode change, removes the lease
  only when the session id and generation match. Another session can't cancel the owner.
  A nonce written under that lease stops counting (arming rule 3).
- **Short lock transactions.** The watcher verifies outside `state.lock`, against the
  fetched tip as a fixed snapshot. Then it takes the lock briefly to check that the tip and
  the trust inputs it used are still current, and records the results. If they changed, it
  throws its work away. A hook that finds the lock busy skips, as today, so a long check
  never makes a prompt wait. The one exception is a prompt that carries the wake marker:
  that hook waits up to 2 seconds and blocks the turn if it still can't read (arming
  rule 3).
- **The polling watcher covers the idle time.** It keeps running until one of these
  happens:
  - it wakes the session;
  - its session ends;
  - it reaches its own deadline (8 hours), set below the hook `timeout` (the tests accepted
    86,400 s).

  During a cooldown it keeps polling but doesn't wake. After a wake, the woken turn's
  `Stop` arms the next watcher, which respects the cooldown that is still running. So an
  idle session stays covered until the deadline, and the next prompt re-arms. In the
  tests, a hook that ran past its `timeout` was killed (exit 143) and woke nothing
  (Appendix A, Q1b).
- **A ring during a cooldown isn't lost.** It uses the same waiter as a ring that meets a
  closed gate (section 8), one per session. In the lease owner's session, once the ring is
  served, the waiter also waits out the rest of the cooldown, then goes through the final
  transaction. If the session ends, the waiter's deadline passes or a check fails, nothing
  wakes, and the message waits for the person's next prompt or `/relevo:inbox`, as with
  wake off.
- **It doesn't outlive its session.** In an interactive session, a background hook kept
  running after the session ended (Appendix A, Q1c). So the watcher checks every cycle that
  its parent is still the Claude Code process that started it, and exits when it isn't.
- **`FileChanged` input has no `permission_mode`.** A ring therefore uses the mode the lease
  recorded at the last `Stop` or `UserPromptSubmit`.

### The last step before a wake

A watcher, polling or ring waiter, may have worked for minutes on what was true when it
started. So the decision to exit 2 is one short transaction under `state.lock`, right
before the exit. It checks again, against the state as it is now:

- the lease exists and names this watcher's session and generation, and its Claude Code
  process is alive and is this watcher's parent;
- wake is still `on`, and the trigger is still `poll` or `doorbell`;
- the mode the lease recorded is `default` or `plan`. The current mode is known only at the
  next `UserPromptSubmit`, which is why the veto in arming rule 3 exists;
- the session looks idle: its last hook was `Stop`, not `UserPromptSubmit` (below);
- the cooldown has passed, the budget has room, and no nonce is outstanding;
- the tip and the trust inputs the verification used are still current, and the ids it is
  about to announce are verified and not yet announced.

If all of them hold, the same transaction marks the ids announced, takes one wake from the
budget, starts the cooldown and records the new nonce with the lease generation. All of it
goes to `state.json`; the lease is only read. Only then does the watcher release the lock,
print the notice and exit 2. If any check fails, it writes nothing and doesn't wake. When the failed check can pass later (the session is busy, the cooldown is
running), the watcher goes back to waiting, within its deadline; otherwise it exits 0.
The state is written by atomic replace and committed before the exit, so a crash in between
loses that notice (and, with the nonce left outstanding, the session's later wakes). It
never adds a wake.

**Idle is best effort.** `UserPromptSubmit` marks the session busy in the lease and `Stop`
marks it idle, and the final transaction wakes only an idle session. But `/compact` runs no
`UserPromptSubmit` (Appendix A, Q3c), and a prompt can start between the check and the
exit. The person's own `UserPromptSubmit` and `Stop` still skip when the lock is busy, so
a busy mark or a mode recheck can be missed; the veto still checks the current mode on the
woken turn. In `-p`, a wake that finished during a turn entered that turn with no
`UserPromptSubmit` (Q1a, Q5), so the veto didn't run. If that also happens in an
interactive session, what gets in is the fixed notice, never a message body, and the
unconsumed nonce stops later wakes in that session. Whether it happens is open (below).

### Open before wake can be implemented

1. **A wake during a busy interactive turn.** Test whether an `asyncRewake` exit 2 that
   lands during a turn of an interactive session enters that turn without
   `UserPromptSubmit`, as it did in `-p` (Q1a, Q5). If it does, decide whether that window
   can be closed or is accepted as described above.
2. **The veto under contention, tested with Relevo itself:** a busy lock, an unreadable
   `state.json`, a cancelled or replaced lease, a nonce left outstanding, two watchers
   reaching the final transaction together, and a person typing the marker. Q8 only
   covered the plain case.
3. **A refill the person controls.** Decide whether to add one. A command such as
   `relevo wake rearm` would have the same gate as `relevo set`: it checks that stdin and
   stdout are terminals, which a pseudo-terminal helper can fake (README, limit 4), and
   an agent allowed to run commands can edit `RELEVO_HOME` anyway. In `default` and
   `plan`, running it would need the person's approval unless an allow rule covers it.

### What wake does not protect, said plainly

- **The notice limits what Relevo puts in the turn, not what Claude does in it.** A woken
  Claude can go back to the work it was doing. It can read the mailbox files directly with
  any tool, or run commands its permissions already allow. The guard only catches some Bash
  text, so it is a speed bump, not a wall.
- **The permission mode is only part of the picture.** Arming only in `default` and `plan`
  helps, but even `default` can carry broad allow rules, and a person approving a plan
  moves a session out of `plan`.
- **Turn origin.** On 2.1.235 a woken turn fires `UserPromptSubmit` like a typed one, with
  the same input keys. Some signals exist, but none is a contract:
  - the wrapped prompt text, which a person can also type;
  - `stop_hook_active` on the `Stop` that ends the turn;
  - the transcript's `origin` field.

  So the strict rule applies: in a wake-enabled session, every automatic path shows only
  the notice, and the text waits for `/relevo:inbox` (Appendix A, Q3).
- **What would close the gap** is the same thing as for README limit 3: native provenance
  and approval inside Claude Code
  ([anthropics/claude-code#87954](https://github.com/anthropics/claude-code/issues/87954)).

**Release conditions.** Wake ships only with tests, run with Relevo itself (Appendix A
used a stand-in hook), showing:

- no message body reaches the model on any automatic path in a wake-started session,
  `hook_run` included;
- the `UserPromptSubmit` block stops a woken turn when the mode has changed (it did with a
  stand-in hook, Appendix A Q8);
- the veto and the final transaction hold in every case of open item 2;
- an answer to open item 1.

## 10. Review: 18 points and what changed

The review of the first draft numbered its points by part:

- A1 to A10, on the format;
- B1 to B6, on faster delivery;
- E1 and E2, on extension points.

Each one below has the corrected rule or, where the risk stays, the reason it is accepted.
Rows marked **Partial** still have an item in section 9, "Open before wake can be
implemented".

# | Point | Rule now, or accepted limitation
---|---|---
A1 | The first pin is trust on first use, not proof of the mailbox's identity | `init --mailbox-id` and `trust` compare the id with one obtained through another channel; the remote and the id are shown together; without a local pin, no v2 delivery; the doc says PR review isn't checked by the receiver (section 2)
A2 | A reset must not weaken policy quietly | A separate `reset-mailbox-id` with a terminal, showing the old and new ids and the consequences; revocations, seen ids, `min_format` and the sender floor stay (section 2)
A3 | `-I <from>` is right only under conditions | Strict parsing of `from` first; literal principals; a key under two principals is dropped in either list before the intersection (section 3)
A4 | Namespace migration was missing | Two effective files from the same validated entries, `namespaces="git"` and `namespaces="relevo-msg"`; the mailbox's own `namespaces` option is never copied (section 3)
A5 | Carry the revocation rules over, not just "a check" | Sticky union, fail-closed, pinned ∩ current, conflicting keys dropped, revoked keys left out of the file and passed with `-r`, Relevo's own fingerprint check, held by key (section 3)
A6 | Reinsertion after losing local state | **Accepted limitation**: re-adding the original pair is accepted again until expiry (30 days at most). The history check was the slow lookup, and v1 was already replayable after a rollback or a state loss (section 6)
A7 | `newer` had no verifiable envelope | A frozen six-line envelope from v2 on; signature, mailbox pin, recipient, path and expiry checked before `newer`; a different envelope means a new folder that old clients ignore (sections 3 and 4)
A8 | Cached decisions must follow their inputs | Every decision records its inputs (path, modes, file digests, mailbox pin, trust and revocation digests) and is reused only while they match, held messages included. Separate verified, announced and read states; accepted ids kept apart for dropping duplicates (section 6)
A9 | Routing between the folders | `inbox/` only v1, `msg/` only versioned; both files regular and size-bounded; one five-message budget for both (section 4)
A10 | The repository's `format` can be rolled back | A local sender floor that only rises, an unknown `format` refused, a rollback ignored with a warning; `min_format 2` is still needed on the receiver (section 5)
B1 | The notice doesn't limit what the woken Claude does | Residual risk stated plainly; release only with tests showing no body on any automatic path (section 9)
B2 | Telling who started the turn blocks release | Tested (Appendix A, Q3): on 2.1.235 it can't be told reliably, so in a wake-enabled session every automatic path shows only the notice, and the text waits for `/relevo:inbox` (sections 7 and 9)
B3 | Refuse bypass, and the mode name alone isn't enough | **Partial.** Arms only in `default` and `plan`, read from each turn's `Stop`; missing or unknown modes are refused; each `UserPromptSubmit` and `Stop` checks the mode again. A change made while idle runs no hook, so the woken turn meets a veto that fails closed: the wake marker with a mode other than `default` or `plan` is blocked without reading any state, and a nonce that can't be confirmed is blocked too (section 9). Open: the veto under contention, tested with Relevo itself (section 9, open item 2)
B4 | Keep "announced" apart from "read" | **Partial.** Verified, announced and read are separate states (section 6). Announcing, the budget debit and the start of the 10-minute cooldown happen in one transaction with the final checks; notices collapse; 3 wakes per session, never refilled inside a session, because nothing proves who ran `relevo inbox`. Open: whether to add a refill the person controls (section 9, open item 3)
B5 | Bound the work a writer can cause | One gate for every fetch. It reserves the fetch before releasing the lock and records attempts apart from successes (section 7). A ring that meets a closed gate stays pending, derived from the ring file's mtime, and a per-session waiter retries it until a later fetch succeeds (section 8). Also: time bounds that kill each subprocess's process group, `ssh-keygen` included; size-capped reads; 200 new candidates per check; a storage limit enforced while the fetch runs (section 8)
B6 | Watcher ownership and lifecycle | **Partial.** A lease tied to the session's Claude Code process, renewed by its hooks, separate from `state.lock`; owner-scoped cancelling; verification outside the lock. A final transaction checks generation, owner, mode, idle, cooldown, budget and any outstanding nonce, and commits the wake before exit 2. `-p` is detected and refused (section 9, Appendix A). Open: what an interactive wake does during a busy turn (section 9, open item 1)
E1 | Keep the transport open, with a tighter contract | Bounded listing and reads, one snapshot id per check, exact bytes, a trust read that fails explicitly; no remote data picks an adapter; authenticity also depends on the trust and revocation rules (section 11)
E2 | Separate wake from delivery | Three separate local settings (section 7); levels closed; envelope frozen; local hardening and revocation updates need no new wire format (section 11)

## 11. Extension points

Point | Open or closed | Rule
---|---|---
Transport | Open, named and versioned | The interface lists names under a prefix with a bound, reads exact bytes with a size bound, puts a set of files as one change, and returns one snapshot id per check (for git, the tip). Reading the trust files fails explicitly: missing and unreadable are different answers, and both stop delivery where v1 stops it. Git is transport 1. The transport is chosen in local config from the adapters built into the client; nothing remote picks or loads an adapter. A transport can't change what counts as authentic: that depends on the file, its signature, the local pins and the trust and revocation rules.
Trigger (doorbell) | Open, local | Anything local can update `RELEVO_HOME/ring`. It carries no data (section 8).
Level | Closed | A fixed list per format version: `notify`, `suggest`. A level changes only the wording of the frame, never what the receiver may do. `act` is refused for good, not reserved.
Content, wake, trigger | Closed, local | Section 7. Never carried in a message.
Envelope | Closed for good under `msg/` | A different envelope needs a new top folder (`msg3/`), not a new version number under `msg/` (section 3).
Header keys after the envelope, trust, revocation, framing | Closed | Changing any of them is a new format version, except local verification hardening and revocation updates, which need no new wire format.

## 12. What 0.2.0 implements

**In the code** (`plugins/relevo/bin/relevo`), with tests in `tests/test_v2.py` and
`tests/test_v2_verify.py`:

- **Reading `msg/<me>/`** as in sections 3 and 4: regular files within their limits, the
  frozen envelope parsed strictly, `ssh-keygen -Y verify -n relevo-msg -I <from>` against
  `effective_msg_signers` with `-r`, Relevo's own fingerprint and revocation check, `to`,
  the pinned `mailbox` and the exact path, then the v1 time rules. A good signature by a key
  that is not an effective signer is held by that key's fingerprint. `relevo: <n>` with n > 2
  and a good envelope is recorded `newer`, with the fixed notice. v2 records live under
  `m2:<id>`, apart from v1 ones; an id read in one folder is never shown from the other.
- **One budget** of 5 messages per hook run across `inbox/` and `msg/`, oldest first by id.
- **The mailbox id** (section 2): `relevo init --mailbox-id`, or `init` and `relevo trust`
  asking the person to type the id before showing it; `relevo reset-mailbox-id`; a different
  id in the repository is a warning in `status` and `trust`, never accepted on its own.
  Without a valid local pin, `msg/` is not checked and the person is told; v1 is unaffected.
- **`relevo set min_format 2`**, which only goes up. From then on `inbox/` files are rejected.
- **Decisions follow their inputs** (section 6): rejected, expired and `newer` records keep a
  digest of the path, both files, the pin, the trust inputs and the plugin version, and are
  reused only while it matches. Held records also need the same files. Records of `msg/` files
  that left the tree are dropped, except read ones, and there is a cap of 10,000.
- **The doorbell** (section 8) with wake off: `relevo set trigger doorbell`, `relevo ring`,
  `SessionStart` returning `watchPaths: [RELEVO_HOME/ring]` on every source (also when the
  lock is busy), and an `async` `FileChanged` hook. There is no `asyncRewake` in
  `hooks.json`, and `trigger` refuses `poll` and `wake`.
- **The gate** (section 7): a non-waiting transaction under `state.lock` that reserves the
  fetch before releasing the lock, a 10-second minimum between ring-triggered fetches, the
  backoff from 30 seconds to 10 minutes, a stale reservation taken after its deadline, and
  the outcome recorded in a second transaction. A pending ring is derived from the ring
  file's mtime, and a tie is not served. One waiter per session, as a lock on a file named
  after the session id; it stops when served, after 15 minutes, or when its parent or
  grandparent process is gone.

**Where the code differs from the text, on purpose:**

- **The ring waiter only fetches.** It verifies nothing and records no message. The next
  prompt sees that the local tip moved and checks it without waiting out `poll_seconds`.
  The result for the person is the same; verifying in the background only matters for wake.
- **The person's own hooks keep 0.1.1's fetch rule:** they hold `state.lock` during their
  fetch, at most once per `poll_seconds`, without backoff. They do respect a live
  reservation (no second fetch while a ring's is in flight), and a pending ring lets the next
  prompt fetch at once, within the backoff and the 10-second ring minimum, and counts as a
  ring attempt. `/relevo:inbox` and `relevo show` wait for a reserved fetch to end before
  their own. Sending, `relevo trust` and `relevo reset-mailbox-id` fetch as in 0.1.1, outside
  the gate: they are steps a person starts, and git's own ref locks cover a rare overlap.
- **`last_success` is the existing field `last_fetch`,** now set to the start of the
  successful fetch, so state written by 0.1.1 keeps working.
- **The digests use git's blob ids** for both files, not `sha256` of their bytes. For change
  detection they are the same; another transport would use its own content ids.
- **Time bounds:** the gated fetch's `git` calls and every `ssh-keygen` run in their own
  process group, and a timeout kills the whole group. A gated fetch has one bound for the
  whole operation (13 seconds), below its reservation's deadline (15). Other `git` calls keep
  0.1.1's per-call timeout. The 512 MB storage watch during a fetch and the size cap on
  listings are not implemented.
- **`FileChanged` has no matcher.** For that event a matcher names literal files in the
  working directory, so the hook filters `file_path` itself and ignores anything but
  `RELEVO_HOME/ring`.

**Settings fail closed.** A `config.json` value of the wrong type or out of range
(`min_format`, `delivery`, `trigger`, `poll_seconds`, `mailbox_id`) stops delivery with a
notice; absent fields take their defaults, so 0.1.1 configs keep working. A pin that is a
string but not 32 hex characters stops only format 2.

**Cross review.** Another agent (Codex) reviewed the diff for defects and for cases that
don't follow these rules, and found eight. All are fixed, each with a test: the same id in
`inbox/` and `msg/` shown twice in one run; a `newer` record kept after its expiry;
`/relevo:inbox` fetching over a reserved fetch; a gated fetch whose subprocesses could
outlive its reservation; a prompt that bypassed the ring minimum; a waiter that kept
fetching after `trigger prompt`; config values accepted by Python's loose equality
(`true` as 1); held records outside the 10,000 cap. A second pass confirmed the fixes and
found one more, also fixed: the cap counted read ids too. It also noted that sending and the
terminal commands still fetch outside the gate; that is deliberate (above).

**Tested with the real binaries:** a 0.1.1 sender reaches a 0.2.0 receiver; a 0.1.1
receiver ignores `msg/` and records nothing about it; a `RELEVO_HOME` written by 0.1.1 is
taken over by 0.2.0 and back with nothing shown twice (`TestWithRelease011`). On Claude Code
2.1.337, with the plugin loaded by `--plugin-dir` in `-p`, `SessionStart` returned the
`watchPaths`, a `relevo ring` from another process fired the plugin's `FileChanged` hook,
its gated fetch started 0.7 seconds after the ring, and the next `UserPromptSubmit`
delivered the message. That turn was started by a notice from Claude's own background Bash
task, not by a person: with content `full`, the text reaches such turns too, as in 0.1.1
(Appendix A, Q3a). It is the turn-origin limit of section 9, not something the doorbell
adds.

## 13. What 0.3.0 adds: sending format 2

**In the code** (`send_message`, `sending_format`, `sign_v2`), with tests in
`tests/test_v2_send.py`:

- **The format to send** is the higher of the mailbox's `format` (in `.relevo/mailbox` at the
  fetched tip) and the client's own floor, `sender_format` in `config.json`. Sending raises
  the floor to what it saw; nothing lowers it. A mailbox that goes back to `format: 1` gets
  format 2 anyway, with a warning on `send` and in `relevo status`.
- **It fails closed, with no fallback:** a malformed `.relevo/mailbox`, or a `format` other
  than 1 or 2 («update Relevo»), stops sending. Format 2 needs a valid local mailbox pin, and
  a mailbox id different from the pin stops sending too. Nothing is pushed in any of these
  cases, and no format 1 copy is sent instead.
- **The message** is `msg/<to>/<id>.md` with the frozen envelope bound to the local pin, then
  `created` and `level`, and `msg/<to>/<id>.sig`, from `ssh-keygen -Y sign -n relevo-msg`
  over the exact bytes of the file, with the same key that signs the commit. Both go in one
  signed commit. The size limits apply with the longer header, and the signature must fit in
  8192 bytes.
- **Each push attempt decides in one step under `config.lock`:** it reads the floor and the
  pin as they are now, checks them against the tip it is about to build on, and raises the
  floor. The message is built with that same pin, and a retry after the pin changed builds
  and signs it again. Every other command that changes `config.json` (`set`, `trust`,
  `reset-mailbox-id`) re-reads it under the same lock and changes only its keys, so a
  command that loaded the config earlier can't undo a raised floor; `sender_format` and
  `min_format` only go up there too. A send that decided before another one raised the
  floor may still push format 1: it decided first.
- **A `.relevo/mailbox` that is there but is not a regular file, or is too large,** counts as
  malformed, not as missing.
- **Keys:** a path to a key file, or git's `key::<public key>` for a key held by the agent.
  A key with a passphrase asks for it in the terminal, as git does for the commit; that was
  not tested here.
- **`relevo status`** shows the format it would send, or why sending is blocked.
- **`--dry-run`** decides the format against the last fetched tip, without fetching, and
  records nothing.

**Where the code differs from the text, on purpose:**

- **The floor rises when the client sends,** not on every fetch. A client that only reads
  keeps sending what the mailbox asks for at that moment; the floor only protects what it has
  already sent in format 2. `relevo status` reads the mailbox without raising it.
- **A missing `.relevo/mailbox` is not an error:** with the floor at 1 it means format 1, as
  in 0.1.1; with the floor at 2 the client keeps sending format 2, bound to its pin.

**Tested with the released binaries:** a 0.1.1 receiver does not see what a format 2 sender
writes and records nothing about it, and the same `RELEVO_HOME`, on 0.3.0, delivers it once;
a 0.2.0 receiver delivers it (`TestSendWithRelease011`). A copy of a real test mailbox, with
its people's own keys, sent and received format 2 the same way.

**Cross review.** Codex reviewed the diff and found four defects, all fixed with a test: a
send that had loaded its config before another send raised the floor could still send
format 1; a `relevo set` or a mailbox id pin that had loaded the config earlier could write
the floor back down; a `.relevo/mailbox` too large to read, or a folder, counted as missing;
`key::` keys failed to sign format 2. It also pointed at tests that did not prove what they
said (a dry run that could have fetched; no 0.2.0 receiver); those were rewritten. A second
pass confirmed those fixes and found three narrower races, also fixed with tests: the format
decision and the raise of the floor were two steps, and a retry could reuse a message built
and signed for the previous pin, or build one with a pin it had not checked. Not
covered by a test: a signature over 8192 bytes (no usual key makes one) and a passphrase
prompt.

## Appendix A. Feasibility on Claude Code 2.1.235

Tested on 8 December 2026 with Claude Code 2.1.235 on macOS, model Haiku 4.5. Nothing here
used the Relevo plugin. The test hooks are a small script that appends its stdin to a log;
it is not part of the repository.

**Setup.**

- **One throwaway project per run**, with `--setting-sources project,local`, so no user
  settings, user hooks or installed plugins load, and a clean environment.
- **The "watcher"** is a `Stop` hook with `async: true`, `asyncRewake: true` and
  `timeout: 120`. It sleeps 6 seconds and exits 2 with a harmless line on stderr.
- **A counter caps it at 3 wakes per run.** The counter is written before the exit, and a
  pid file lets you kill the watcher.
- **Headless runs** used `claude -p … --output-format stream-json --verbose
  --include-hook-events`.
- **Interactive runs** drove the real terminal UI through a pseudo-terminal (Python `pty`),
  typing keystrokes.
- **Evidence** comes from the hook log (each hook's stdin) and the session transcript. Ids,
  paths and timestamps are redacted.

Q | Question | Observed | Evidence | UNVERIFIED
---|---|---|---|---
1a | Do `async` + `asyncRewake` work in settings hooks and in plugin hooks? | Yes, both. In `-p`, a `SessionStart` hook that exited 2 after 3 s, during a 12-second Bash call, reached Claude in the same turn. The same hook in a plugin loaded with `--plugin-dir` behaved the same. | Settings and plugin runs both show `hook_response … "exit_code": "2", "outcome": "error", "stderr": "Wake test 1 of 3 …"`; the transcript has a queued command with `<task-notification> <summary>Stop hook feedback</summary> … Stop hook blocking error from command "SessionStart:startup": Wake test 1 of 3 …`. Claude's reply mentions the test line. | Whether a wake that finishes during a turn also enters that turn in an interactive session
1b | Largest `timeout`, and what happens when it runs out | `timeout: 86400` was accepted and the hook ran normally. A hook with `timeout: 2` that slept 6 s was killed: exit 143, no stderr, nothing reached Claude. The docs give no maximum (default 600). | `hook_response … "exit_code": "143", "outcome": "error", "stderr": ""`; the hook's line after its sleep never reached the log. | The real upper bound, if there is one
1c | How long a plain `async` hook (no rewake) lives | In `-p`, it was cancelled when the session ended (3 s in). In an interactive session it ran through 30 idle seconds and **kept running after the session ended** (Ctrl+C twice, then SIGTERM): it was reparented to pid 1 and finished its own 90 seconds. | `-p`: `hook_response … "outcome": "cancelled"`, last tick 1 s before the session ended. Interactive: 36 ticks before closing; the hook process was alive afterwards (`ppid 1`), and ticks continued after the close. | Ending with `/exit` instead of Ctrl+C
2 | Does an exit 2 wake an idle interactive session? | **Yes.** After one typed prompt and its answer, nobody typed again. The watcher woke the session 6 s after each `Stop`, three times, and the cap stopped it. Each wake was a full turn: Claude answered, and `Stop` ran again. | Hook log: `Stop` (+5.2 s) → wake (+11.3) → `UserPromptSubmit` (+11.3) → `Stop` (+13.2) → wake (+19.2) → … → `cap` after the third. | —
3a | Does `UserPromptSubmit` fire on a woken turn, and can it be told apart? | **It fires.** Its input has the same keys as for a typed prompt: no `source`, `origin` or similar field. The only difference is the `prompt` text, which arrives wrapped: `<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>Stop hook blocking error from command "…": <stderr>`. A person can type that text too. The `Stop` that ends a woken turn has `stop_hook_active: true`; after a typed prompt it is `false`. The transcript marks the entry `origin: {"kind": "task-notification"}` against `{"kind": "human"}`, but that format isn't documented for hooks. | Hook log: `UserPromptSubmit` keys on both kinds of turn are `cwd, hook_event_name, permission_mode, prompt, prompt_id, session_id, transcript_path`. | Whether other non-human turns (scheduled tasks, messages from other sessions) look the same
3b | A typed prompt that arrives with a wake | The wake's turn ran first. The prompt typed 0.3 s after the wake waited and then ran as a separate turn. Each turn had its own `UserPromptSubmit` and `prompt_id`; nothing was merged or lost. | Hook log: wake (+11.2) → `UserPromptSubmit` with the wrapped text (+11.3) → `Stop` with `stop_hook_active: true` (+13.0) → `UserPromptSubmit` «Reply with the single word two.» (+13.1) → `Stop` with `stop_hook_active: false`. | A prompt typed in the same instant as the wake
3c | Compaction | `/compact` ran `PreCompact` (`trigger: manual`), then `SessionStart` with `source: compact`. Neither carries `permission_mode`, and **no `UserPromptSubmit` fired for `/compact`**. The next typed prompt fired `UserPromptSubmit` as usual. | Hook log: `PreCompact` (+38.6) → `SessionStart {source: compact}` (+54.7) → `UserPromptSubmit` «…five.» (+61.0). | Automatic compaction, and a wake during compaction
4a | Does the input carry `permission_mode`? Which values? | `UserPromptSubmit` and `Stop` carry it; **`SessionStart` doesn't (the key is missing)**, and neither does `FileChanged` or `PreCompact`. In `-p`, `default`, `acceptEdits`, `plan`, `dontAsk` and `bypassPermissions` arrived as given. `auto` arrived as `auto` on `UserPromptSubmit`, and then as `default` on `Stop` in the same turn: the session switched itself (a `status` event with `permissionMode: "default"`, probably because auto mode isn't available for that model). | Six `-p` runs, one per mode. `SessionStart` keys: `cwd, hook_event_name, session_id, source, transcript_path`. | Why `auto` fell back
4b | A mode change mid-session | Seen on the next `UserPromptSubmit`/`Stop`: after Shift+Tab, `default` → `acceptEdits` → `plan`. No hook runs on the change itself. In `plan`, Claude wrote a plan and called `ExitPlanMode`. The test driver's next Shift+Tab landed in the plan-approval dialog about 3 s later and approved it, so the session went to `acceptEdits`, and that turn's `Stop` said so. This is not a spontaneous change: it is the driver's key, and it shows that a plan approval changes the mode inside a turn. | Hook log: «six» `acceptEdits`/`acceptEdits`; «seven» `UserPromptSubmit` `plan`, `Stop` `acceptEdits`. Transcript: `ExitPlanMode` at t, «User has approved your plan» at t+3.2 s, within a few tenths of a second of the driver's Shift+Tab. | —
5 | In `-p`, can an async hook wake anything before the session closes? | It can't start a new turn after the last answer: a plain `async` hook is cancelled at teardown. An `asyncRewake` hook that finishes while a turn is still running is delivered into that turn, as a queued command (Q1a). | `-p` runs: one `UserPromptSubmit` per run (none for the wake), `num_turns: 2`. | Whether a wake that finishes during a turn also enters that turn in an interactive session
6 | Can `FileChanged` serve as the doorbell? Can it wake? | **Yes, for a path outside the project**, named in `watchPaths` by a `SessionStart` hook. Creating that file fired `FileChanged` (`event: "add"`) within a second. An `asyncRewake` `FileChanged` hook that exited 2 woke the idle session (the next `UserPromptSubmit` carried the wrapped text). **Repeated rings work.** In a second run the file already existed, and updating its mtime (what `relevo ring` would do) fired `FileChanged` with `event: "change"` each time; each ring woke the session. Three rings 0.2 s apart produced a single `FileChanged`. After `/compact` a ring still fired and woke the session (the `SessionStart` hook with `source: compact` returned `watchPaths` again). A file in the project folder named only through the matcher (`ring.txt`), created after the session started, did not fire within 15 s. `FileChanged` input has no `permission_mode`. | Hook log: `FileChanged {file_path: <home>/ring, event: add}` → `UserPromptSubmit` with `<task-notification>…` in the same second; second run: `FileChanged {event: change}` → woken turn, three times out of three, burst → one event. | Whether the watch survives compaction without `SessionStart` returning `watchPaths` again
7 | Can a hook tell `-p` from an interactive session? | Through the environment: `CLAUDE_CODE_ENTRYPOINT` was `sdk-cli` in `-p` and `cli` in the interactive session. | Logged by `SessionStart` and `UserPromptSubmit` hooks in both kinds of session. | Whether it stays that way: it isn't documented
8 | Does `decision: "block"` from `UserPromptSubmit` stop a woken turn? | **Yes.** A `UserPromptSubmit` hook blocked the prompt when it carried the test signal. The woken turn never reached the model: no reply and no `Stop`. The person saw "UserPromptSubmit operation blocked by hook", the reason and the original (wrapped) prompt. | Hook log: wake → `UserPromptSubmit` (blocked) and nothing after it; terminal: `UserPromptSubmit operation blocked by hook: … Original prompt: <task-notification>…`. | —

**Decisions from these results.**

Result | Decision
---|---
A woken idle session runs a full turn (Q2) | `wake` is feasible on 2.1.235 and stays in the proposal, off by default.
`UserPromptSubmit` fires on woken turns, and nothing documented tells them apart (Q3a) | With wake on, every automatic path shows only the notice, the person's turns included. The text waits for `/relevo:inbox` (section 7).
`SessionStart`, `FileChanged` and `PreCompact` have no `permission_mode` (Q4a, Q6, Q3c) | Only `Stop` arms the watcher. A ring uses the mode the lease recorded, and `UserPromptSubmit` and `Stop` check it again.
The mode changes mid-session, sometimes inside a turn, with no hook for the change itself (Q4a, Q4b) | Arm only when that turn's `Stop` says `default` or `plan`. Any other value, a missing one or a change cancels the watcher. A change made while idle is caught by the woken turn's `UserPromptSubmit`, which blocks the turn (Q8).
A hook past its `timeout` is killed and wakes nothing; a plain `async` hook outlives an interactive session (Q1b, Q1c) | The watcher has its own deadline below `timeout`, and it exits when its parent Claude Code process is gone.
`asyncRewake` works the same in plugin hooks (Q1a) | It can ship in the plugin's `hooks.json`; no user settings needed.
In `-p`, nothing wakes after the last answer (Q5) | No watcher in `-p`. It is detected with `CLAUDE_CODE_ENTRYPOINT`, and anything but `cli` doesn't arm (Q7).
In `-p`, a wake that finishes during a turn enters that turn with no `UserPromptSubmit` (Q1a, Q5) | Wake only a session the lease records as idle, in the final transaction. Whether the same happens in an interactive session is open (section 9, open item 1).
A `FileChanged` hook on a `watchPaths` path wakes an idle session, ring after ring, and close rings arrive as one (Q6) | The doorbell needs no polling process: `SessionStart` returns `RELEVO_HOME/ring` in `watchPaths` on every source, `compact` included (section 8).
The wake reaches Claude wrapped as "Stop hook feedback … Stop hook blocking error" (Q1a) | The notice's wording has to make sense inside that wrapper.

**Side effects of the tests.**

- Trusting each throwaway folder added an entry for it to the user's Claude Code state
  file.
- In the `plan` turn, Claude wrote its plan file to the user's plans folder. The file was
  deleted after the run.

## Appendix B. Sources

- Claude Code hooks reference, <https://code.claude.com/docs/en/hooks>: `async`,
  `asyncRewake`, timeouts, common input fields (`permission_mode`), `UserPromptSubmit`
  triggers, `Stop` input, `FileChanged`, behaviour with `-p`.
- Claude Code permission modes, <https://code.claude.com/docs/en/permission-modes>.
- OpenSSH `ssh-keygen` manual, <https://man.openbsd.org/ssh-keygen>: `-Y verify`, `-I`, `-r`,
  `check-novalidate`, the allowed signers format and `namespaces`.
- Git protocol v2 (`ls-refs`), in git's own documentation (`gitprotocol-v2`).
- GitLab.com rate limits, in GitLab's documentation (git operations per user and project).
- **From blog posts and vendor articles, not official documentation:** the cost of the SSH
  handshake per `ls-remote` and how much `ControlMaster` saves, and EDR products flagging
  periodic outbound traffic as beaconing. Treat these as reasons for the defaults (jitter,
  opt-in), not as measured facts.
