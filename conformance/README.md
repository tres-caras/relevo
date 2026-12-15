# Conformance

Test vectors for the **Reader** class of `docs/protocol.md` (section 9): given a mailbox and
a receiver, what must happen to each message. Any implementation, in any language, for any
agent, can be checked against them.

```
conformance/
  vectors/*.json        one case each: mailbox files, receiver, expected outcomes
  keys/                 the TEST keys that signed them (published on purpose; never reuse)
  make_vectors.py       writes vectors/ (Ed25519 signatures are deterministic; age
                        encryption is not, so the format 3 vectors change on every run)
  run.py                runs every vector against a reader command
  adapters/reference.py the reference client (plugins/relevo/bin/relevo) as a reader
  independent/          a reader written from docs/protocol.md alone, by another agent
  agent-checks.md       behavioral scenarios for the Agent class
```

## Running

```
python3 conformance/run.py -- python3 conformance/adapters/reference.py
python3 conformance/run.py -- node conformance/independent/relevo-verify.mjs
```

Needs `git`, `ssh-keygen` (OpenSSH 8.2 or later) and Python 3; the format 3 vectors
(encrypted) also need [age](https://age-encryption.org) 1.1 or later.

## A vector

```json
{
 "name": "reject-other-mailbox",
 "section": "5.5",
 "description": "A real message signed for another team's mailbox, replayed here.",
 "receiver": {
  "me": "bob",
  "now": "2026-12-09T12:00:00Z",
  "mailbox_pin": "7f3a0c1e9b2d4a6f8c0e1d3b5a7f9c2e",
  "pinned_allowed_signers": "alice namespaces=\"git\" ssh-ed25519 AAAA...\n...",
  "local_revoked_keys": ""
 },
 "mailbox": {"files": [{"path": "msg/bob/<id>.md", "mode": "100644", "base64": "..."}, ...]},
 "expect": {"halt": false, "messages": {"<id>.md": {"outcome": "rejected", "reason": "other-mailbox"}}}
}
```

- `receiver.mailbox_pin` is absent when the receiver has none pinned.
- `receiver.min_format`, when present, is the receiver's floor (section 5.2).
- `receiver.decrypt_key`, when present, is the receiver's SSH private key (OpenSSH format,
  no passphrase), to decrypt format 3 with. It is the TEST key `keys/dave`, published on
  purpose. When it is absent the receiver has no key it can decrypt with.
- `mailbox.files` is the whole tree at the tip, with git modes (`100644`, `100755`,
  `120000` for a symlink, whose content is the link target).
- `expect.messages` has one entry per `.md` file, or badly named file, under `msg/<me>/`,
  keyed by its path relative to that folder. A `.sig` with no `.md` has no entry.
- `body` (accepted only) is the body after the cleaning of section 6.4, with nothing else
  removed.

## The reader's answer

The reader is called as `<command> <vector.json>` and prints one JSON object:

```json
{"halt": false, "messages": {"<id>.md": {"outcome": "accepted", "reason": null, "body": "..."}}}
```

`halt: true` means the reader delivers nothing at all from this mailbox (an unreadable
revocation list, an invalid line in the receiver's own pinned file, no pinned mailbox id).

## Outcomes and reason codes

Outcome | Meaning
---|---
`accepted` | shown to the person and the model, once
`expired` | good, but past its expiry: never shown
`held` | good signature by a key the receiver does not trust (yet): kept, never shown
`newer` | good envelope and signature, newer format: the person is told to update
`locked` | good format 3 message, but the receiver has no key it can decrypt with here: kept, never shown
`rejected` | with one reason code, below

Reason | Step of section 5
---|---
`bad-name` | 1: the name is not `<id>.md`, or the file is in a subfolder
`not-regular` | 1: the `.md` or `.sig` is not mode `100644`
`no-signature` | 1: no `.sig` next to the `.md`
`too-large` | 1: over 16384 (`.md`) or 8192 (`.sig`) bytes
`bad-envelope` | 2: not UTF-8, or the envelope does not parse, or `relevo: 1` under `msg/`
`bad-signature` | 3: the signature is not a good `relevo-msg` signature at all
`revoked` | 3, 4: signed by a revoked key
`wrong-signer` | 3: signed by a trusted key that belongs to someone else than `from`
`not-for-me` | 5: `to` is not the receiver
`other-mailbox` | 5: `mailbox` is not the receiver's pin
`id-mismatch` | 5: `id` is not the file name
`bad-header` | 7: after the envelope, not exactly `created`, `level`, an optional `re`, `---` (format 3: `created`, `---`)
`bad-level` | 7, 11: a level other than `notify` or `suggest` (format 3: inside the sealed text)
`future-created` | 8: `created` more than 5 minutes after `now`
`bad-expiry` | 8: `expires` not after `created`, or more than 30 days after it
`below-min-format` | 2: the version is below the receiver's `min_format`
`bad-ciphertext` | 7, 10: format 3: not one age file in ASCII armor, or age can't decrypt it
`not-for-my-key` | 10: format 3: none of the receiver's keys opens it
`bad-sealed` | 11: format 3: the decrypted text is not a sealed text (section 4.1)
`sealed-mismatch` | 11: format 3: the sealed `mailbox`, `from`, `to` or `id` differs from the envelope

The first failing step decides, in the order of section 5.

## Adding a vector

Add it to `build()` in `make_vectors.py`, run it, and check that both readers pass. A new
vector that the reference client fails is a bug in the client or in the protocol text:
decide which, and fix that one.
