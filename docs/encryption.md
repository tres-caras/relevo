# Encrypted messages (proposal)

**Status: proposed, not implemented.** Messages are readable by everyone who can read the
mailbox (README limit 1). This page says how Relevo could encrypt them, what that would and
would not hide, and what it would cost, so a team can decide whether it is worth it. Nothing
here is in the code.

## Contents

1. Who can read a message today
2. What encryption would hide, and what it would not
3. The tool: `age`, with the SSH keys Relevo already has
4. A message, encrypted
5. Checks on the receiving side
6. Costs and limits
7. Turning it on for a mailbox
8. Open questions
9. Recommendation

## 1. Who can read a message today

The text of a message is a plain file in the mailbox repository. It can be read by:

- everyone with read access to the repository;
- the git host, and the administrators of the account or organization the repository lives in;
- anyone who later gets a copy: a clone, a backup, a fork.

Deleting the file does not help: it stays in the git history.

For a trial, a private mailbox that only its members can read, plus the rule «nothing you
wouldn't commit to a shared repository», is enough. Encryption matters when people want to
send things that only the recipient should read.

## 2. What encryption would hide, and what it would not

**Hidden:** the body of the message, from everyone except the recipient and the sender.

**Still visible**, because the receiver needs it before it can decrypt anything, and git
shows it anyway:

- who wrote to whom (the folder, `from`, `to`), when, and how often;
- the size of the message, unless it is padded (section 8);
- the level (`notify`, `suggest`) and the expiry, if they stay in the header.

**Not protected:**

- **The past, once a key leaks.** The ciphertext stays in the history for good. Whoever gets a
  recipient's private key later can read every old message to that key. Revoking the key
  stops new messages; it does not protect old ones. There is no forward secrecy.
- **The endpoints.** The decrypted text reaches the receiver's Claude session, its
  transcript and whatever that session does with it, as today.

## 3. The tool: `age`, with the SSH keys Relevo already has

Relevo does no cryptography of its own (design principle 5). The candidate is
[age](https://age-encryption.org), a small, audited file encryption tool with a stable
format. It matters here because **age can encrypt to an SSH public key** (`ssh-ed25519` and
`ssh-rsa`) and decrypt with the matching private key file. Relevo already holds every
member's SSH public key in `allowed_signers`, so nobody would have to hand out new keys.

What that means in practice:

- `age` (or a compatible implementation such as `rage`) becomes a dependency. Today Relevo
  needs only git, Python's standard library and `ssh-keygen`.
- **Decryption needs the private key file.** age does not use the ssh-agent, so a key that
  only lives in the agent can't decrypt. A key with a passphrase asks for it.
- **Hardware keys (`ed25519-sk`) and ECDSA keys can't decrypt** with age's SSH support.
  People with those keys would need a second, decryption-only key, listed separately.

## 4. A message, encrypted

A new message format, under its own top folder like format 2 (`msg3/`, or a version inside
`msg/` with the frozen envelope; section 8). The envelope stays readable; the body becomes an
age file. Sketch:

```
relevo: 3
mailbox: 7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e
from: alice
to: bob
id: 20261208T153000Z-1f2e3d4c5b6a7980
expires: 2026-12-15T15:30:00Z
level: suggest
encryption: age
---
-----BEGIN AGE ENCRYPTED FILE-----
...
-----END AGE ENCRYPTED FILE-----
```

- **Recipients:** every key of the recipient that the sender trusts (in the sender's pinned
  list and the mailbox's current one, not revoked), **plus the sender's own key**, so the
  sender can read what they sent.
- **Inside the ciphertext**, before the body, the plaintext repeats `mailbox`, `from`, `to` and
  `id`. Without that, someone could take Alice's ciphertext, sign it under their own name and
  send it to Bob: Bob would read Alice's words attributed to someone else. The receiver
  checks that the inner header equals the outer one.
- **The signature** stays as in format 2: `ssh-keygen -Y sign -n relevo-msg` over the exact
  bytes of the whole file, ciphertext included, in a `.sig` next to it. The receiver checks
  it before decrypting anything.

## 5. Checks on the receiving side

In this order, and nothing is shown if any step fails:

1. Everything format 2 checks: file modes and sizes, the envelope, the signature by an
   effective signer who is the `from`, revocation, the mailbox pin, the recipient, the path,
   the times.
2. Decrypt with the receiver's private key, within the hook's time budget.
3. The inner header equals the outer one.
4. Then, as today: the body is cleaned and shown as data from that person.

A message the receiver can't decrypt (no usable key, a wrong recipient set) is recorded
with the reason and not shown.

## 6. Costs and limits

- **A lost key loses the messages.** Nobody can read them again, not even an administrator.
  A key rotation has to happen before the old key is gone, or the waiting messages are lost.
- **No forward secrecy** (section 2).
- **One more dependency** for every member, and one more thing to keep updated.
- **The private key has to be readable by the hook.** It becomes the secret that decides who
  can read everything, so whatever can read that file (including an agent with a shell, see
  README limit 5) can read every message.
- **Searching and auditing get harder.** Only the two people involved can read a thread,
  which is the point, but also means nobody else can investigate a problem.

## 7. Turning it on for a mailbox

The same way format 2 rolls out, never silently:

1. Release a client that can read encrypted messages and still sends unencrypted ones.
2. When everyone has updated, the team sets encryption as required for the mailbox through a
   reviewed pull request (for example a line in `.relevo/mailbox`; section 8).
3. Each sender keeps a floor, as with `sender_format`: once it has sent encrypted, it never
   sends in the clear to that mailbox again.
4. Each receiver can refuse unencrypted messages from then on, with a terminal step that
   only goes up, like `min_format`.

There is no falling back to the clear when encryption fails: the send stops and says why.

## 8. Open questions

- **Where the version lives:** format 3 inside `msg/`, using the frozen envelope, or its own
  folder. The envelope rule in format-v2.md, section 3, allows either.
- **How the mailbox says «encrypt»:** today `.relevo/mailbox` is exactly three lines and the
  parser is strict. Adding a line needs a new version of that file.
- **Padding:** whether to round message sizes up (to 1 KB, for instance) so that the size
  says less.
- **Keys that can't decrypt** (hardware keys, ECDSA): a separate decryption key per person,
  and where it is listed.
- **More than one recipient:** today a message has one `to`. Group messages would need a
  recipient list in the envelope.
- **Implementation:** the `age` binary as a subprocess (like `ssh-keygen` today) versus a
  library, which would break the «standard library only» rule.

## 9. Recommendation

Don't build it until a pilot shows people need to send things that only the recipient may
read. Until then: a private mailbox only its members can read, the «nothing sensitive» rule,
and format 2 with `min_format 2`. If it is built, it gets its own review, as format 2 did,
before any code.
