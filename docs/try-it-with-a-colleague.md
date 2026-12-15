# Try Relevo with a colleague

About 20 minutes for two people. In this guide they are Alice and Bob; use your own short
lowercase names (letters, digits, `.`, `_`, `-`).

You need git 2.34 or later, Python 3.9 or later, and an agent: Claude Code with plugins, or
Codex, Cursor or another agent that speaks MCP. The two of you don't need the same one: a
message sent from Claude Code is read in Codex and the other way around. Everyone needs
Relevo 0.3.0 or later (0.4.0 for Codex, Cursor and other MCP agents): this guide sets the
mailbox up in message format 2, which binds every message to this one mailbox
([format-v2.md](format-v2.md)).

## 1. Each person: make a signing key

Use a key only for Relevo, so you can revoke it without touching anything else.

```bash
ssh-keygen -t ed25519 -f ~/.ssh/relevo_ed25519 -C "relevo-alice"
```

If you have a hardware security key, prefer `-t ed25519-sk`: every message then needs a
touch, so nothing can sign as you in the background.

On macOS, keep the passphrase in the keychain:

```bash
ssh-add --apple-use-keychain ~/.ssh/relevo_ed25519
```

## 2. Each person: get the command-line tool

```bash
git clone https://github.com/tres-caras/relevo ~/relevo
alias relevo=~/relevo/plugins/relevo/bin/relevo   # add it to your shell profile
relevo line --me alice --signing-key ~/.ssh/relevo_ed25519.pub
```

The last command prints your line for the key list, something like:

```
alice namespaces="git" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA... 
```

Send it to whoever creates the mailbox.

## 3. One person: create the mailbox repository

The mailbox is its own repository, shared by the two of you:

- **new, empty and private**, only for Relevo: not a code repository, and not Relevo's own;
- **if the messages are about work, on the git host your team already uses** (GitHub,
  GitLab, an internal server), in an organization account your team controls. For a
  personal side project, a private repository on one person's own account is fine;
- **only the two of you have access**, read and write. Everyone who can read it can read
  every message: they are not encrypted (step 8).

Create it, give both people write access, then:

```bash
git clone <mailbox-url> relevo-mailbox && cd relevo-mailbox
mkdir .relevo inbox
cat > .relevo/allowed_signers <<'EOF'
alice namespaces="git" ssh-ed25519 AAAA...alice's key...
bob namespaces="git" ssh-ed25519 AAAA...bob's key...
EOF
touch .relevo/revoked_keys inbox/.keep
printf 'relevo-mailbox: 2\nid: %s\nformat: 2\n' "$(python3 -c 'import secrets; print(secrets.token_hex(16))')" > .relevo/mailbox
cat .relevo/mailbox
git add . && git commit -m "Relevo mailbox" && git push origin main
```

`.relevo/mailbox` holds the **mailbox id**, 32 random characters, and `format: 2`, which
tells everyone's Relevo to send format 2. Send the id to your colleague **over another
channel** (a chat, in person), not only through the repository: in step 4 each person types
the id they were given, and Relevo checks it against the repository. That is what binds
your messages to this mailbox: a message copied here from another mailbox, or a mailbox
file someone swapped, doesn't match.

From now on, change `.relevo/allowed_signers` only through a pull request that the other
person reviews. If your host can enforce that for that one path, turn it on. Relevo doesn't
depend on it: each person pins the list and has to accept a new key on their own machine.

Messages are pushed straight to `main`, so don't require pull requests for the whole
branch.

## 4. Each person: connect to the mailbox

In your own terminal, not through Claude:

```bash
relevo init --remote <mailbox-url> --me alice --signing-key ~/.ssh/relevo_ed25519.pub \
  --mailbox-id <the id you were given>
```

It shows every key in the list with its fingerprint. **Check your colleague's fingerprint
with them over another channel** (in person, on a call) before you type `trust`. This is the
one moment where a wrong key could slip in. If the repository's id is not the one you typed,
`init` refuses: ask before going on.

Then refuse old format 1 messages from now on. Everyone in this mailbox sends format 2, so
nothing is lost, and it closes the replay of a message from another mailbox:

```bash
relevo set min_format 2
```

Both steps only go one way. From now on you refuse format 1 messages. Your first send
fixes your own sending at format 2 as well: after that, Relevo never sends format 1 to this
mailbox again, even if the repository later says `format: 1`.

Your state lives in `~/.relevo`. `relevo status` should now show your pinned mailbox id,
`accepts from 2 (min_format)` and `sending: format 2`.

## 5. Each person: install the plugin

```bash
claude plugin marketplace add tres-caras/relevo
claude plugin install relevo@relevo
```

Restart Claude Code.

Recommended, in `~/.claude/settings.json`: the `deny` rule keeps Claude's file tools from
rewriting what you trust, and the `ask` rule makes every send prompt, on top of the
plugin's own check.

```json
{
  "permissions": {
    "deny": ["Edit(~/.relevo/**)"],
    "ask": ["Bash(*relevo* send *)"]
  }
}
```

Both rules match text, so a determined agent can get around them (for example through
`sh -c`). For a real boundary, use Claude Code's sandbox and keep `~/.relevo` and `~/.ssh`
out of its writable paths. If you run Claude Code with permissions bypassed, send a test
message first and check that you are asked before it goes out (with Claude Code 2.1.235 it
asks, but that isn't documented behaviour).

### 5b. If you use Codex, Cursor or another MCP agent instead

Skip the plugin and add Relevo's MCP server ([mcp.md](mcp.md)). For Codex, in
`~/.codex/config.toml`:

```toml
[mcp_servers.relevo]
command = "python3"
args = ["/Users/you/relevo/mcp/relevo_mcp.py"]   # where you cloned it in step 2
```

Keep `~/.relevo` and `~/.ssh` out of the agent's writable paths (Codex: don't add them with
`--add-dir`). There is no hook in Codex, so messages don't show up by themselves: ask your
agent "did anything arrive through Relevo?" and it reads them with `relevo_inbox`. To send,
ask it to send a message; Codex shows you a dialog with the exact recipient, level and text,
and nothing leaves until you choose "True". In `codex exec`, with no one to answer the
dialog, nothing is sent.

## 6. Send and receive

Alice, in a Claude Code session (with Codex: "send bob a notify through Relevo: Hi Bob...",
then accept the dialog):

```
/relevo:send bob notify Hi Bob, this is my first Relevo message.
```

Claude shows the recipient, level and text, then asks permission to run `relevo send`.
Approving that prompt is approving the send.

Bob: start a new session, or just keep working. The plugin checks when a session starts and
at most once a minute while you write prompts. You'll see a line like
`Relevo: 1 new message from alice (notify)`, and Claude gets the text as data from Alice.
At the start of a session Claude doesn't speak first: it tells you on your first prompt
(for example, "what arrived?"). To check right away: `/relevo:inbox`. A message counts as
read once a session got it; to read it again, `relevo log` lists the ids and
`relevo show <id>` prints one.

Try a `suggest` too, for example asking Bob's session to look at a branch. Bob's Claude
should tell Bob what arrived and wait for him, not go do it.

For what to send and when (a handoff, a review request, a question, research context, an
on-call heads-up), see [use-cases.md](use-cases.md).

A message can be up to 7,000 characters; for anything longer, send where to find it (a
branch, a document). If many messages pile up, a session shows the 5 oldest and says how
many are left; `/relevo:inbox` shows them 20 at a time.

## 7. When something goes wrong

- `relevo status` shows your setup, the pinned keys and any key changes waiting for you.
  If it says `sending: BLOCKED`, the reason follows: usually the mailbox id is not pinned
  (run `relevo trust` and type the id) or the repository now says another id (ask your
  team; if they really changed it, `relevo reset-mailbox-id`).
- `relevo log` lists every message the plugin processed, with the reason for each
  rejection.
- A colleague's new key was merged into the mailbox: review it and run `relevo trust`.
- A key was lost or someone leaves: `relevo revoke <name>`. Everyone's plugin stops
  accepting that key at the next check and never accepts it again.

## 8. What not to send, and encrypting

Format 2 messages are not encrypted. Everyone with access to the mailbox reads every
message, and so do the git host and the administrators of the account it lives in. They
also stay in the git history after the files are deleted. Don't send passwords, tokens,
customer data or anything you wouldn't commit to a shared repository. The limits are
listed in the [README](../README.md#limits-said-plainly).

To encrypt, both of you install [age](https://age-encryption.org) (`brew install age`).
Then `relevo send --encrypt` (or "send it encrypted" to `/relevo:send`) encrypts the text to
your colleague's key: only they can read it. To encrypt everything, set `format: 3` in
`.relevo/mailbox` and, each of you, `relevo set min_format 3`. Two things to know:

- age reads the private key file, not the ssh-agent. If your key has a passphrase (step 1),
  encrypted messages wait until you run `relevo inbox` in a terminal, which asks for it.
- Who writes to whom, when and roughly how much stays visible, and old messages are only as
  safe as the key: [encryption.md](encryption.md) has the details and the costs.

## Stopping

```bash
claude plugin uninstall relevo@relevo
rm -rf ~/.relevo
```
