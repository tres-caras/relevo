# Independent Relevo reader notes

Runner final line: `51/51 vectors passed`

The revised protocol and the supplied vectors agree on all 51 outcomes. Ten additional
checks covered both mailbox-list size boundaries, blob and non-blob modes, a revocation
directory represented by a descendant, CR at signer-line edges, and invalid UTF-8 in both
list types.

## Round 1 findings after the revision

| Earlier point | Status in round 2 |
| --- | --- |
| Mailbox metadata (§§3.1, 5.5) | Still open in the snapshot interface. The reader uses the local mailbox pin and ignores `.relevo/mailbox` as §3.1 directs. The interface has no field for the optional format floor in §5. |
| Signer and revocation list syntax (§§3.2–3.3) | Settled in part. §3.2 permits a bare key or exactly `namespaces="git"`, defines whitespace and comments, and makes invalid UTF-8 invalidate its line. §3.3 adopts the whitespace and comment rules. Both lists still accept canonical standard base64 with or without padding, require the declared type to match the SSH blob type, and require OpenSSH to recognize the key. The revocation list uses the same key type allowlist and per-line UTF-8 rules. §3.3 does not explicitly carry those two rules over. |
| List files and missing inputs (§§3.2–3.3) | Settled. An absent or ineligible mailbox signer list grants no trust. Any blob mode is eligible up to 262144 bytes. An absent mailbox revocation list contributes no revocations. A present one must have mode `100644`, fit within the same limit, and have valid lines. A missing or invalid local revocation list or pinned signer list halts delivery. An empty local revocation list is valid. |
| Intersecting signer lists (§§2, 3.2, 5.3) | Still open. The reader requires the same fingerprint and principal in both lists. A fingerprint assigned to more than one principal in either list is ambiguous even if intersecting the lists would yield one assignment. Duplicate copies of one assignment are harmless. A valid, unrevoked signature by an ambiguous key is held. |
| Revocation union (§§2, 3.3, 5.3–5.4) | Still open in the snapshot interface. The reader supplies the union to OpenSSH and checks the local list independently. A standalone invocation has no writable receiver state in which to retain revocations for the next run, as §2 requires of a stateful receiver. |
| Discovery and competing file errors (§5.1 and the conformance README) | Still open in the protocol. The README calls for a result for badly named files. The reader tries every path below `msg/<me>/` except `.sig` companions, rejects nested candidates as `bad-name`, and checks name, mode, companion presence, then size. It assumes unique tree paths and base64-encoded file contents. |
| Envelope grammar (§§4, 5.1–5.2) | Settled in part. §4 limits versions to one through four digits with no leading zero and rejects CR in header lines while allowing it in the body. The reader verifies the original bytes and removes body CR during §6.4 cleaning. It still applies the ID regex alone, without checking the ID's date or its relation to `created`. It decodes a UTF-8 BOM as a character, so a BOM before the envelope fails parsing and one in the body is removed by §6.4. |
| OpenSSH diagnostics (§§4, 5.3) | Still open. The reader extracts the SHA-256 fingerprint from OpenSSH's output with `LC_ALL=C`. If `verify` fails but `check-novalidate` succeeds for a key already effective under the claimed principal, the reader reports `bad-signature`. §5.3 does not specify that fallback. The snapshot answer omits the fingerprint on held messages because its schema only supplies an outcome and reason. |
| Final separator and header errors (§§4, 5.7) | Settled in part. §4 explicitly allows EOF immediately after `---` and gives it an empty body. The reason-code split is still a reader choice. An invalid `created`, missing or misspelled `level: ` prefix, CR in a header, or bad separator is `bad-header`. An otherwise well-formed level line with an unsupported or empty value is `bad-level`. |
| Time boundaries (§§4, 5.8) | Settled. §5.8 defines `now >= expires` as expired, includes exactly 300 seconds of future skew and exactly 2592000 seconds of lifetime, and excludes invalid UTC dates, hour 24, and second 60. The reader checks whole-second timestamps by round-tripping them through Node. |
| Stateful delivery and model output (§§5–6) | Still open in the snapshot interface. Replay records, held-key status changes, framing, delivery limits, and read receipts require a stateful or model-facing host. The CLI returns the full body after §6.4 cleaning as the README specifies. |

## New ambiguities

- **Future-version headers (§§4, 5.2, 5.6).** Section 4's CR rule refers to lines
  through `---`, while the frozen envelope ends at `expires` and step 6 returns
  `newer` before interpreting the rest. The reader requires UTF-8 throughout and six
  LF-terminated envelope lines without CR. It leaves the signed suffix opaque when the
  version is greater than 2.
- **Blob identity in snapshots (§§3.2–3.3 and the conformance README).** The protocol
  distinguishes Git object types, while the snapshot supplies only mode and bytes.
  The reader treats regular-file modes and `120000` as blob indicators. For revocations,
  a path with descendants is treated as a present directory even if it has no explicit
  tree entry. The interface cannot distinguish an absent entry from an empty directory
  omitted by a snapshot producer.

## Round 3

Runner final line: `52/53 vectors passed`

- Section 3.2 now replaces malformed UTF-8 with U+FFFD in both signer lists. The reader
  ignores full-line and trailing comments as before. A replacement in a principal,
  option, key type, or base64 field fails the field's grammar.
- Section 5, steps 6 and 8, now classifies `now >= expires` as `expired` after signature
  and address checks, before checking for a newer version or parsing the rest of version
  2. Step 8 still checks creation skew and lifetime for live version 2 messages.
- Vector `41-reject-expires-before-created` expects `rejected/bad-expiry`. Its expiry is
  `2026-12-09T10:59:59Z` and its receiver time is `2026-12-09T12:00:00Z`, so step 6
  requires `expired`. A temporary copy with receiver time `2026-12-09T10:55:00Z` returned
  `rejected/bad-expiry` at step 8.
- Section 3.3 still leaves the revocation-list decoding rule implicit. The reader treats
  its reference to §3.2's comment rules as including replacement in comments. Malformed
  UTF-8 in either revocation key field still invalidates the list and halts delivery.
  The other open points above remain open.

## Round 4

Runner final line: `53/53 vectors passed`

- Section 5, step 6, now decides `expired` or `newer` only for versions above 2. For
  version 2, the reader parses the remaining header at step 7 and checks the date
  constraints at step 8 before deciding expiry at step 9.
- Vector 41 now returns `rejected/bad-expiry` at step 8. Vector 42 verifies expiry at
  the exact timestamp for version 2, and vector 49 verifies expiry for a newer version.
- The expiry order is clear. The earlier questions about UTF-8 in a newer version's
  suffix (§§4, 5.2, 5.6) and revocation-list decoding (§3.3) remain open.

## Round 5

Runner final line: `57/57 vectors passed`

- Sections 4 and 5.7 allow one optional `re: <id>` line after `level` and before
  `---`. The reader uses the existing ID regex and returns `bad-header` for a
  malformed, duplicate, or misplaced reply header. The body starts after the separator
  in either form. Signature verification still covers the original bytes (§5.3).
- Section 4 and `docs/sessions.md` make this a syntax check. Section 6.3 includes
  `re` in model-facing metadata, and §7 permits routing when local send history
  identifies the verified sender as the original recipient. The snapshot answer
  contains the outcome, reason, and accepted body.
- The ID grammar gives a regex and describes a UTC time in parentheses (§4).
  The reader applies the regex to `re` just as it does to `id`. The text gives
  no separate calendar or chronology check for the reply target. The conformance
  README's `bad-header` description still omits the optional line.

## Round 6: version 3 (encrypted) and `min_format`

Runner final line: `72/72 vectors passed`

What the reader now does:

- Step 2: after the envelope parses, a receiver `min_format` above the version gives
  `rejected/below-min-format`, before the signature is checked. A non-integer floor is a
  reader error.
- Step 6: only versions above 3 are `newer` or `expired` without further parsing.
- Step 7, version 3: `created`, then `---` (`bad-header` otherwise, as the README's row
  says); then the armor: `-----BEGIN AGE ENCRYPTED FILE-----`, one or more lines of 1 to 64
  characters from `[A-Za-z0-9+/=]`, `-----END AGE ENCRYPTED FILE-----`, a final LF and
  nothing after it (`bad-ciphertext` otherwise).
- Steps 8 and 9 as for version 2. An expired version 3 message is decided before any key
  is written or age is run.
- Step 10: the receiver's `decrypt_key` goes to a mode-0600 file in a fresh temporary
  directory. `ssh-keygen -y -P '' -f <key>` must succeed and give `ssh-ed25519` or
  `ssh-rsa`. If it does not, or there is no key, or `age` is not on PATH, the result is
  `locked`. Otherwise the armor alone goes to `age -d -i <key>` on stdin. If age prints
  the line `age: error: no identity matched any of the recipients`, the result is
  `not-for-my-key`. Any other failure is `bad-ciphertext`. age's stderr is only matched,
  never printed.
- Step 11: anything after the first NUL must be NUL, and the text before it must be
  strict UTF-8 (`bad-sealed` otherwise). The header must be `relevo: 3`, then `mailbox`,
  `from`, `to` and `id` with the envelope grammars, a `level: ` line, an optional
  `re: <id>`, then `---`, with no CR in any header line (`bad-sealed` otherwise). Then the
  four fields are compared with the envelope (`sealed-mismatch`), and then the level value
  is checked (`bad-level`). The accepted body is the sealed body after section 6.4 cleaning.

Gaps, ambiguities and how the reader resolved them:

- **Reason codes for step 7, version 3 (§5.7 and README).** §5.7 only says "rejected". The
  README splits the cases: a bad `created` or `---` is `bad-header`, and a bad armor is
  `bad-ciphertext`. The reader follows the README. A CR on an armor line, a missing final
  LF and trailing text all count as armor errors.
- **Armor alphabet (§4.1).** The text says "1 to 64 base64 characters" and doesn't say
  whether `=` counts. The reader allows `=` anywhere on the line. age's own armor rules
  are stricter: every line but the last has exactly 64 columns, and padding goes only at
  the end. Ciphertext that passes §4.1 but not age becomes `bad-ciphertext` at step 10.
- **Which age error is "not for my key" (§5.10).** §5.10 separates "no key of the
  receiver's opens it" from "malformed, tampered", but doesn't say how a reader tells them
  apart. The protocol doesn't name the age error line; the task brief supplied it. A file
  whose recipient stanza for this key was tampered with may produce some other error and
  become `bad-ciphertext`. A file with no SSH stanzas at all becomes `not-for-my-key`.
- **How to detect `locked` (§5.10, README `decrypt_key`).** "A type age can't decrypt with,
  a passphrase" is not tied to a test. The reader runs `ssh-keygen -y` with an empty
  passphrase and checks the key type. Neither document says what happens when
  `decrypt_key` is present but is not a valid private key. The reader treats that as
  `locked` and doesn't halt. I checked by hand that an ECDSA key, a key with a passphrase
  and a PATH without age each give `locked`.
- **Level outside `notify`/`suggest` inside the sealed text (§§4.1, 5.11 and README).**
  The §4.1 template writes the level as `<notify | suggest>`, so `level: act` could be
  "not a sealed text" (`bad-sealed`). §5.11 says only "rejected", and the README's
  `bad-level` row cites step 7 only. Vector 68 expects `bad-level`. I saw that expectation
  in the runner's failure listing before writing step 11, so this choice was not made from
  the text alone. The reader mirrors version 2: a malformed `level: ` prefix is
  `bad-sealed`, and a well-formed line with another value is `bad-level`. It checks the
  value after the envelope comparison, in the order §5.11 lists them.
- **Grammar error or mismatch in the sealed fields (§§4.1, 5.11).** The template writes
  `mailbox: <the envelope's mailbox>`, so any difference could be read as a mismatch. The
  reader checks each field's grammar first (`bad-sealed`) and compares only valid values
  (`sealed-mismatch`).
- **Strictness of the sealed header (§4.1).** "Parses strictly" doesn't repeat §4's rules
  on line endings: LF only, a CR makes the line not match, and a file may end right after
  `---`. The reader applies §4's rules. The text also doesn't say whether a BOM, or a
  `relevo:` value other than `3`, is "not a sealed text". The reader treats both as
  `bad-sealed`.
- **`min_format` values (§5.2, §5 "Replay", README).** The allowed values are not stated:
  an integer, at least 2, and what to do with an invalid floor. The reader rejects a
  non-integer floor as a reader error. With a floor of 4 or more it rejects version 3 as
  `below-min-format`. It never applies the floor to the `newer` decision, because step 2
  only compares "below".
- **Outputs the snapshot can't carry (§§5.10, 6.3).** `locked` must be "decided again when
  what made it locked changes", and §6.3 puts "came encrypted" in the delimiter. The CLI
  answer has no field for either, as with the earlier stateful points.

Follow-up after a review (made by the session that owns the change, not from the spec
alone): a sealed text whose first five lines are well-formed `key: value` lines but not the
expected ones (for example `relevo: 4`, or a `mailbox` value that is not 32 hex) is now
`sealed-mismatch`, not `bad-sealed`. §5.11 now says what "well-formed" means.
