# Try Relevo with a colleague

About 20 minutes for two people. In this guide they are Alice and Bob; use your own short
lowercase names (letters, digits, `.`, `_`, `-`).

You need git 2.34 or later, Python 3.9 or later, and Claude Code with plugins.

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

Create an **empty, private** repository on the git host your team already uses (GitHub,
GitLab, an internal server). Give both people write access. Then:

```bash
git clone <mailbox-url> relevo-mailbox && cd relevo-mailbox
mkdir .relevo inbox
cat > .relevo/allowed_signers <<'EOF'
alice namespaces="git" ssh-ed25519 AAAA...alice's key...
bob namespaces="git" ssh-ed25519 AAAA...bob's key...
EOF
touch .relevo/revoked_keys inbox/.keep
git add . && git commit -m "Relevo mailbox" && git push origin main
```

From now on, change `.relevo/allowed_signers` only through a pull request that the other
person reviews. If your host can enforce that for that one path, turn it on. Relevo doesn't
depend on it: each person pins the list and has to accept a new key on their own machine.

Messages are pushed straight to `main`, so don't require pull requests for the whole
branch.

## 4. Each person: connect to the mailbox

In your own terminal, not through Claude:

```bash
relevo init --remote <mailbox-url> --me alice --signing-key ~/.ssh/relevo_ed25519.pub
```

It shows every key in the list with its fingerprint. **Check your colleague's fingerprint
with them over another channel** (in person, on a call) before you type `trust`. This is the
one moment where a wrong key could slip in.

Your state lives in `~/.relevo`.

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

## 6. Send and receive

Alice, in a Claude Code session:

```
/relevo:send bob notify Hi Bob, this is my first Relevo message.
```

Claude shows the recipient, level and text, then asks permission to run `relevo send`.
Approving that prompt is approving the send.

Bob: start a new session, or just keep working. The plugin checks when a session starts and
at most once a minute while you write prompts. You'll see a line like
`Relevo: 1 new message from alice (notify)`, and Claude gets the text as data from Alice.
To check right away: `/relevo:inbox`.

Try a `suggest` too, for example asking Bob's session to look at a branch. Bob's Claude
should tell Bob what arrived and wait for him, not go do it.

For what to send and when (a handoff, a review request, a question, research context, an
on-call heads-up), see [use-cases.md](use-cases.md).

A message can be up to 7,000 characters; for anything longer, send where to find it (a
branch, a document). If many messages pile up, a session shows the 5 oldest and says how
many are left; `/relevo:inbox` shows them 20 at a time.

## 7. When something goes wrong

- `relevo status` shows your setup, the pinned keys and any key changes waiting for you.
- `relevo log` lists every message the plugin processed, with the reason for each
  rejection.
- A colleague's new key was merged into the mailbox: review it and run `relevo trust`.
- A key was lost or someone leaves: `relevo revoke <name>`. Everyone's plugin stops
  accepting that key at the next check and never accepts it again.

## 8. What not to send

Everyone with access to the mailbox reads every message, and so does the git host. Don't
send passwords, tokens, customer data or anything you wouldn't commit to a shared
repository. The limits are listed in the [README](../README.md#limits-said-plainly).

## Stopping

```bash
claude plugin uninstall relevo@relevo
rm -rf ~/.relevo
```
