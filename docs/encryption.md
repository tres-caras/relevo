# Encrypted messages (format 3)

**Status: implemented in 0.7.0.** A format 3 message carries its level, its `re` and its
body encrypted to the recipient's SSH keys with [age](https://age-encryption.org). The
mailbox is still a git repository and there is still no server. The normative rules are in
[protocol.md](protocol.md), sections 4.1, 5 and 8; this page is the design record: what is
hidden and what is not, why age, why signing comes after encrypting, and how a team turns
it on. It replaces the proposal of 0.5 (PR #4), whose open questions section 9 answers.

## Contents

1. Who can read a message
2. What format 3 hides, and what it does not
3. The tool: `age`, with the SSH keys Relevo already has
4. The message
5. Sign the ciphertext, and seal who it is for
6. Checks on the receiving side
7. Sending: whose keys
8. Turning it on
9. Costs and limits
10. The proposal's open questions, answered
11. Not done yet

## 1. Who can read a message

In format 2 the text is a plain file in the mailbox repository. Everyone with read access
to it can read it: the members, the git host and the administrators of the account or
organization it lives in, and anyone who later gets a copy (a clone, a backup, a fork).
Deleting the file does not help: it stays in the git history.

In format 3 only the holder of a private key the message was encrypted to can read it: the
recipient. Not the sender (section 7), not the host, not the other members.

## 2. What format 3 hides, and what it does not

**Hidden:** the body, the level (`notify` or `suggest`) and `re` (which message this one
answers, that is, which messages belong to one conversation).

**Still visible to anyone who can read the repository**, because the receiver needs it
before it can decrypt anything, or because git shows it anyway:

- **who wrote to whom**: the folder `msg/<to>/`, `from`, `to`; and the signature names the
  signer's key;
- **when**: `created`, `expires`, the id (which starts with the time) and the commit;
- **how often**, and in which order;
- **roughly how long**: the sealed text is padded to a multiple of 512 bytes, so the size
  says which 512-byte step the message is in, no more. Each extra key of the recipient
  adds a little;
- **which of the recipient's keys** it was encrypted to: age's SSH stanzas carry a short
  tag of each recipient key.

**Not protected:**

- **The past, once a key leaks.** The ciphertext stays in the history for good. Whoever
  gets the recipient's private key later reads every message ever encrypted to it.
  Revoking the key stops new messages; it does not protect old ones. **There is no
  forward secrecy**: a mailbox that is only a git repository has no way to agree on
  short-lived keys with someone who is offline.
- **Against a future quantum computer.** age's SSH recipients use X25519 (ed25519 keys) or
  RSA, which a large enough quantum computer could break. Someone who keeps a copy of the
  repository today could read it then ("harvest now, decrypt later"). age warns about this
  when it encrypts to SSH keys. Its post-quantum keys are a different kind of key, not SSH
  keys (section 11).
- **The endpoints.** The decrypted text reaches the receiver's agent session, its
  transcript and whatever that session does with it, as before. The sender's own machine
  keeps the first words of each message it sent (`relevo log --sent` never shows them).
- **A sender who encrypts to the wrong key.** The sender's client picks the keys (section
  7); a modified client could encrypt to anyone. The receiver can't check who else can
  read a message it received.

## 3. The tool: `age`, with the SSH keys Relevo already has

Relevo does no cryptography of its own (design principle 5): it calls `ssh-keygen` for
signatures and now `age` for encryption, both from `PATH`, with fixed arguments.

Why age:

- **It encrypts to the keys the team already has.** age takes an SSH public key
  (`ssh-ed25519`, or `ssh-rsa` of at least 2048 bits) as a recipient and decrypts with the
  matching private key file. Every member's public key is already in `allowed_signers`, and
  every receiver has already pinned the ones it trusts, after comparing fingerprints. So
  nobody hands out new keys, and nobody pins anything new.
- **It is small and does one thing**: encrypt a file to some keys. It has a written,
  stable format (age-encryption.org/v1), several implementations (`age` in Go, `rage` in
  Rust, libraries in other languages). Its ASCII armor keeps the
  file text, which the frozen envelope needs (format-v2.md, section 4): a reader older
  than 0.7 decodes the whole file as UTF-8 and, with armor, says "needs a newer Relevo"
  instead of rejecting it.
- **It is one install away**: `brew install age`, `apt install age`, `winget install
  FiloSottile.age`, or a release binary.

The alternatives, and why not:

- **OpenPGP (`gpg`)**: also on many machines, but it needs its own keys, its own keyring
  and its own trust model, which is exactly what pinning SSH keys replaced. Its format and
  options are large, and getting it wrong is easy.
- **`ssh-keygen` alone**: it signs, it does not encrypt.
- **`openssl`**: can encrypt, but building a hybrid scheme from its primitives is writing
  cryptography, which Relevo does not do.
- **A Python library** (PyNaCl, `cryptography`): would break "standard library only",
  and would still be cryptography assembled here.

What age costs is in section 9.

## 4. The message

```
relevo: 3
mailbox: 7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e
from: alice
to: bob
id: 20261208T153000Z-1f2e3d4c5b6a7980
expires: 2026-12-15T15:30:00Z
created: 2026-12-08T15:30:00Z
---
-----BEGIN AGE ENCRYPTED FILE-----
YWdlLWVuY3J5cHRpb24ub3JnL3YxCi0+IHNzaC1lZDI1NTE5IFZrc2c5USBnTnph
...
-----END AGE ENCRYPTED FILE-----
```

and, inside the age file, the **sealed text**:

```
relevo: 3
mailbox: 7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e
from: alice
to: bob
id: 20261208T153000Z-1f2e3d4c5b6a7980
level: suggest
re: 20261208T120000Z-0a0b0c0d0e0f1011
---
Body text, UTF-8.
<NUL bytes up to a multiple of 512>
```

- It lives under `msg/<to>/`, like format 2, with the same `.sig` next to it.
- `created` stays outside: the receiver checks the dates before decrypting, so an expired
  message is never decrypted, and the commit shows the time anyway.
- `level` and `re` move inside. `re` links messages into a conversation, which says more
  than the text's size does.
- The sealed text starts with `relevo: 3`, so a later version can change it.

## 5. Sign the ciphertext, and seal who it is for

There are two orders: sign the text and encrypt the result, or encrypt and sign the
ciphertext. Format 3 **encrypts first and signs the whole file, ciphertext included**,
then repeats the binding inside the ciphertext. Why:

- **Nothing is decrypted before it is authenticated.** The receiver checks the signature,
  the signer's trust, the revocations, the mailbox, the recipient, the path and the dates
  exactly as in format 2, before decrypting. A stranger's message is held, a revoked
  signer's rejected, an expired message expired, without ever handing their bytes to age.
  It also keeps every format 2 check, and its test vectors, unchanged.
- **The signature covers the exact file**, as in format 2: one rule for every version, and
  the `.sig` stays a plain `ssh-keygen -Y sign -n relevo-msg` over the `.md`.
- **The envelope stays readable for routing**, without trusting anything unsigned.

Signing a ciphertext has one known weakness: the signature says who sent the *ciphertext*,
not who wrote what is inside. Carol could copy Alice's encrypted message to Bob into a new
file, sign it as Carol and push it; age does not say who encrypted (it has no sender
authentication), so Bob would read Alice's words attributed to Carol. The **sealed
binding** closes this: the sealed text repeats `mailbox`, `from`, `to` and `id`, and the
receiver rejects the message unless they equal the signed envelope's. Carol can't produce
a sealed text that says `from: carol` without knowing the plaintext, and she can't change
Alice's ciphertext without breaking it (age authenticates its payload). The same binding
stops a ciphertext from being moved to another id, reader or mailbox. Vector 66 checks it.

The other order (sign, then encrypt) would hide the signature from the repository, but the
signer is visible anyway (`from`, the folder, the commit), and the receiver would have to
decrypt every file, from anyone, before knowing who sent it.

## 6. Checks on the receiving side

protocol.md, section 5, steps 1 to 11. What format 3 adds:

1. Everything format 2 checks, in the same order: file modes and sizes, the envelope, the
   signature by an effective signer who is the `from`, revocation, the mailbox pin, the
   recipient, the path, the dates. A receiver with `min_format 3` refuses formats 1 and 2.
2. After `created`, exactly `---` and one age file in ASCII armor (`bad-ciphertext` if
   not).
3. Expired: recorded as expired, not decrypted.
4. Decrypt with the receiver's key. The key is `decrypt_key` (`relevo set decrypt_key
   <path>`), or else the private key file next to `signing_key`.
   - **No usable key here**: the message is **locked**, not rejected. It is verified, kept,
     never shown, and the person is told why (no key file, a key type age can't use, a
     passphrase with nobody to type it, no `age`). It is checked again when that changes
     (the setting, the key file, `age` on `PATH`, a terminal) and recorded as expired once
     it expires.
   - age says no key of the receiver's opens it: rejected (`not-for-my-key`).
   - age fails otherwise: rejected (`bad-ciphertext`).
5. The sealed text parses strictly; its binding equals the envelope's (`sealed-mismatch`
   if not); its level is `notify` or `suggest`.
6. Then, as always: the body is cleaned, framed as data from that person, and the
   delimiter says `encrypted="yes"`.

**Passphrases.** age does not use the ssh-agent; it reads the private key file and asks
for its passphrase on the terminal. The hook, the agent's shell and the MCP server have no
terminal, so a key with a passphrase leaves encrypted messages locked there, and the
person is told to run `relevo inbox` in a terminal: there age asks for the passphrase (once
per message). A passphrase not given or mistyped decides nothing: the next `relevo inbox`
asks again. Any other failure of age is a rejection, as without a passphrase. The alternative is a Relevo key without a passphrase, readable only by you
(`chmod 600`): any program running as you can then read it, as it could already use an
unlocked ssh-agent to sign as you (README, limit 5).

## 7. Sending: whose keys

The client encrypts each message to the recipient's keys **as the sender sees them**: keys
under that name that are

- in the sender's **pinned** list (the sender compared their fingerprints), **and**
- in the mailbox's current `.relevo/allowed_signers` (not removed), **and**
- revoked nowhere the sender knows of (its local list and the mailbox's), **and**
- of a type age can encrypt to (`ssh-ed25519`, `ssh-rsa`).

Revocations fail closed, as for a receiver: an unreadable revocation list stops the send,
and a revocation seen in the mailbox is kept in the local list, so a writer who deletes it
later can't make the sender encrypt to that key again.

A key that is only in the mailbox's list is never used. Any writer can add a line to the
mailbox, so encrypting to it would let a writer read the messages meant for someone else;
pinning is what stops that, as it stops a writer from signing as someone else.

If no key qualifies, **nothing is sent**: there is no falling back to the clear. The
client says why: the recipient isn't pinned yet (`relevo trust`), or their keys are all of
a type age can't use (a hardware key, ECDSA).

**Not to the sender.** The proposal also encrypted each message to its sender, so the
sender could read it back. Format 3 doesn't: the sender wrote the text and has no need to
read it from the mailbox, and every extra key is one more key whose loss opens the
message (section 9).

**1:n.** A send to several people is already one message per recipient, each with its own
id and signature (protocol.md, section 8). In format 3 each one is also encrypted only to
its own reader: Bob's key opens Bob's copy and nothing else. The sealed binding names the
reader, so a copy moved to another folder is rejected.

**Size.** The file, ciphertext and armor included, stays within 16384 bytes. Armor and
age's own header take room, so a text of around 11000 bytes is the most that fits; a
7000-character body in a Latin alphabet fits, one in a script with 3-byte characters may
not. The client says so and sends nothing.

## 8. Turning it on

The same way format 2 rolled out, never silently:

1. Everyone updates to 0.7.0 or later and installs `age`. A reader older than 0.7 shows a
   format 3 message as "needs a newer Relevo", never as text.
2. Anyone can encrypt one message now, with `relevo send --encrypt` (or `encrypt: true`
   in the MCP tool). The mailbox does not have to ask for it.
3. When everyone can read it, the team sets `format: 3` in `.relevo/mailbox` through a
   reviewed pull request. That is the only change to the mailbox: no new file and no new
   line, the existing `format` line says it.
4. Each sender's floor rises to 3 the first time it sees that (sender floor, protocol.md,
   section 8): from then on it encrypts everything to that mailbox, and never goes back to
   the clear, even if the file is changed back.
5. Each receiver can refuse what is not encrypted: `relevo set min_format 3`, in a
   terminal. It only goes up. With it, a writer can't slip a message in the clear past
   you as if it were from a colleague who encrypts.

`relevo status` says what this computer sends and whether it can decrypt.

## 9. Costs and limits

- **Lost keys lose messages.** A message opens only with the recipient's key. If that key
  is lost, nobody can read the message again, not even an administrator. A new key does
  not open old messages.
- **Changing your key.** Messages already sent to your old key stay readable only with it.
  Keep the old private key until they have been read (they expire within 30 days, so
  that is the longest you need it for messages still waiting).
- **One more dependency** for every member, and one more thing to keep updated. A member
  without `age` can't send format 3 and sees format 3 messages as locked.
- **Keys age can't use.** Hardware keys (`sk-ssh-ed25519@openssh.com`) and ECDSA keys can
  sign but can't decrypt with age. A person with only such keys can't receive encrypted
  messages (section 11).
- **The private key file decides who reads everything.** Whatever can read it, including
  an agent with a shell (README, limit 5), can read every message encrypted to it.
- **Searching and auditing get harder.** Only the recipient can read a message, which is
  the point, but also means nobody else can investigate a problem from the repository.

## 10. The proposal's open questions, answered

- **Where the version lives:** `relevo: 3` inside `msg/`, under the frozen envelope. Old
  readers say "newer"; the vectors that used `relevo: 3` as "a future version" now use 4.
- **How the mailbox says «encrypt»:** its existing `format` line, set to 3. No new line,
  so `.relevo/mailbox` keeps its strict three-line parser.
- **Padding:** yes, inside the ciphertext: NUL bytes to a multiple of 512 bytes. Readers
  accept any amount.
- **Keys that can't decrypt:** not solved yet (section 11). The sender says so and sends
  nothing.
- **Unlocking in the background:** not done; a passphrase means reading at a terminal
  (section 6).
- **More than one recipient:** one encrypted message per recipient, as 1:n already was.
- **Implementation:** the `age` binary as a subprocess, from `PATH`, like `ssh-keygen`.
  The client stays standard library only.

## 11. Not done yet

- **A separate decryption key** for people whose signing key is a hardware or ECDSA key,
  or who want a different key for reading (or age's post-quantum keys). It needs a signed
  list of encryption keys that each receiver pins, as `allowed_signers` is for signing.
- **Forward secrecy**, which needs keys that change and an exchange between people who are
  online at different times; nothing here does that.
- **Hiding who talks to whom**, which a shared git repository can't do.
