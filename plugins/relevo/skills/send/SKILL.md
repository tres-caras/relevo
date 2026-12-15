---
description: Send a message to a colleague through your Relevo mailbox (signed with your SSH key, verified by their machine).
argument-hint: <to> [notify|suggest] <what to say>
disable-model-invocation: true
---

The user wants to send a message through Relevo. Their arguments: `$ARGUMENTS`

1. Work out the recipient, the level and the text.
   - The recipient is the first word. The level is `notify` (default) or `suggest`. Never use any other level.
   - Several recipients go comma-separated, with no spaces (`bob,carol`), at most 20. Each one gets
     their own signed copy; it needs a mailbox in format 2.
   - If the user asked you to write the message, draft it. Keep it short and plain.
   - If this answers a Relevo message that reached this session, note that message's id (the
     `id` attribute it was shown with). The answer then goes back to the session that asked.
   - The text can be at most 7,000 characters. If it is longer, ask the user whether to shorten it,
     split it into several messages, or put the long part somewhere they both can read (a branch,
     a document) and send where it is.
2. Never include secrets, credentials, `.env` contents, tokens, or anything the user did not mean to share.
3. Show the user the exact recipient, level and text (and which message it answers, if any).
4. Send it with ONE Bash call, with the text on stdin:

```bash
"${CLAUDE_PLUGIN_ROOT}/bin/relevo" send --to <to> --level <level> <<'RELEVO_EOF'
<the text>
RELEVO_EOF
```

   When it answers a message, add `--re <that id>` after the level.
   If the user asked for it to be encrypted (only the recipient can read it), add `--encrypt`. A
   mailbox in format 3 encrypts every message anyway. If encryption is not possible (the recipient
   has no key it can be encrypted to), the command says so and sends nothing: never resend it
   without `--encrypt` unless the user says so.

   Use a different delimiter if the text contains a line that is exactly `RELEVO_EOF`.
   The permission prompt for that call is the user's approval: do not try to bypass it.
5. Report the id the command prints. If it fails, report the error and do not retry on your own.
