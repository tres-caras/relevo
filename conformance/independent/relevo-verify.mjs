import { spawnSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const PRINCIPAL = /^[a-z0-9][a-z0-9._-]{0,63}$/u;
const MAILBOX_ID = /^[a-f0-9]{32}$/u;
const MESSAGE_ID = /^\d{8}T\d{6}Z-[a-f0-9]{16}$/u;
const UTC_TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$/u;
const MESSAGE_VERSION = /^[1-9][0-9]{0,3}$/u;
const GIT_BLOB_MODE = /^(?:100[0-7]{3}|120000)$/u;
const FINGERPRINT = /(?:^|\s)(SHA256:[A-Za-z0-9+/]{43})(?=\s|$)/u;
const KEY_TYPES = new Set([
  'ssh-ed25519',
  'sk-ssh-ed25519@openssh.com',
  'ecdsa-sha2-nistp256',
  'ecdsa-sha2-nistp384',
  'ecdsa-sha2-nistp521',
  'sk-ecdsa-sha2-nistp256@openssh.com',
  'ssh-rsa',
]);
const SIGNATURE_START = Buffer.from('-----BEGIN SSH SIGNATURE-----');
const ARMOR_BEGIN = '-----BEGIN AGE ENCRYPTED FILE-----';
const ARMOR_END = '-----END AGE ENCRYPTED FILE-----';
const ARMOR_LINE = /^[A-Za-z0-9+/=]{1,64}$/u;
const DECRYPT_KEY_TYPES = new Set(['ssh-ed25519', 'ssh-rsa']);
const NO_MATCHING_IDENTITY = 'age: error: no identity matched any of the recipients';
const NAMESPACE = 'relevo-msg';
const MAX_MAILBOX_LIST_BYTES = 262144;
const FIVE_MINUTES = 5 * 60 * 1000;
const THIRTY_DAYS = 30 * 24 * 60 * 60 * 1000;
const UTF8 = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true });
const KEY_LIST_UTF8 = new TextDecoder('utf-8', { ignoreBOM: true });

function sshKeygen(args, input) {
  const result = spawnSync('ssh-keygen', args, {
    input,
    encoding: 'utf8',
    env: { ...process.env, LC_ALL: 'C' },
  });
  if (result.error || result.signal) throw new Error('Could not run ssh-keygen');
  return result;
}

// Section 5.10: run age with fixed arguments; its stderr is only matched, never shown.
function age(args, input) {
  const result = spawnSync('age', args, { input, env: { ...process.env, LC_ALL: 'C' } });
  if (result.error?.code === 'ENOENT') return null;
  if (result.error || result.signal) throw new Error('Could not run age');
  return result;
}

// Sections 3.2 and 3.3: validate the public key and get its OpenSSH fingerprint.
function parsePublicKey(type, blob) {
  if (!KEY_TYPES.has(type) || !blob || !/^[A-Za-z0-9+/]+={0,2}$/u.test(blob)) return null;

  const bytes = Buffer.from(blob, 'base64');
  const canonical = bytes.toString('base64');
  if (blob !== canonical && blob !== canonical.replace(/=+$/u, '')) return null;

  const typeBytes = Buffer.from(type);
  if (bytes.length < 4 + typeBytes.length || bytes.readUInt32BE(0) !== typeBytes.length ||
      !bytes.subarray(4, 4 + typeBytes.length).equals(typeBytes)) return null;

  const line = `${type} ${canonical}`;
  const result = sshKeygen(['-l', '-E', 'sha256', '-f', '-'], `${line}\n`);
  if (result.status !== 0) return null;
  const fingerprint = result.stdout.match(FINGERPRINT)?.[1];
  if (!fingerprint) throw new Error('Could not read public key fingerprint');
  return { line, fingerprint };
}

// Sections 3.2 and 3.3: replace malformed UTF-8 before applying line and field rules.
function keyListLines(bytes) {
  return KEY_LIST_UTF8.decode(bytes).split('\n')
    .map(line => line.replace(/^[\t \r]+|[\t \r]+$/gu, ''));
}

// Section 3.2: index each key by all of its listed principals.
function parseSigners(bytes, strict) {
  const signers = new Map();
  for (const line of keyListLines(bytes)) {
    if (line === '' || line.startsWith('#')) continue;
    const fields = line.split(/[\t ]+/u);
    const principal = fields.shift();
    if (fields[0] === 'namespaces="git"') fields.shift();
    const key = PRINCIPAL.test(principal ?? '') && parsePublicKey(fields[0], fields[1]);
    if (!key) {
      if (strict) return null;
      continue;
    }

    if (!signers.has(key.fingerprint)) {
      signers.set(key.fingerprint, { line: key.line, principals: new Set() });
    }
    signers.get(key.fingerprint).principals.add(principal);
  }
  return signers;
}

// Section 3.3: refuse the entire revocation list if any entry is invalid.
function parseRevocations(bytes) {
  const revoked = new Map();
  for (const line of keyListLines(bytes)) {
    if (line === '' || line.startsWith('#')) continue;
    const fields = line.split(/[\t ]+/u);
    const key = parsePublicKey(fields[0], fields[1]);
    if (!key) return null;
    revoked.set(key.fingerprint, key.line);
  }
  return revoked;
}

// Section 3.3: a present revocation list must be a bounded mode-100644 file.
function readMailboxRevocations(files) {
  const path = '.relevo/revoked_keys';
  const file = files.get(path);
  if (file) {
    if (file.mode !== '100644' || file.bytes.length > MAX_MAILBOX_LIST_BYTES) return null;
    return parseRevocations(file.bytes);
  }

  // A snapshot may represent a directory only through its descendants.
  for (const entry of files.keys()) {
    if (entry.startsWith(`${path}/`)) return null;
  }
  return new Map();
}

// Sections 3.1–3.3 and 5.3: trust a unique assignment present in both lists.
function establishTrust(receiver, files) {
  if (typeof receiver.mailbox_pin !== 'string' || !MAILBOX_ID.test(receiver.mailbox_pin) ||
      typeof receiver.pinned_allowed_signers !== 'string' ||
      typeof receiver.local_revoked_keys !== 'string') return null;

  const pinned = parseSigners(Buffer.from(receiver.pinned_allowed_signers), true);
  const localRevoked = parseRevocations(Buffer.from(receiver.local_revoked_keys));
  const mailboxRevoked = readMailboxRevocations(files);
  if (!pinned || !localRevoked || !mailboxRevoked) return null;

  const mailboxSigners = files.get('.relevo/allowed_signers');
  const current = mailboxSigners && GIT_BLOB_MODE.test(mailboxSigners.mode) &&
      mailboxSigners.bytes.length <= MAX_MAILBOX_LIST_BYTES
    ? parseSigners(mailboxSigners.bytes, false)
    : new Map();
  const revoked = new Map([...localRevoked, ...mailboxRevoked]);
  const effective = new Map();
  const lines = [];

  for (const [fingerprint, key] of pinned) {
    const mailboxKey = current.get(fingerprint);
    if (revoked.has(fingerprint) || key.principals.size !== 1 || mailboxKey?.principals.size !== 1) {
      continue;
    }
    const [principal] = key.principals;
    if (!mailboxKey.principals.has(principal)) continue;
    effective.set(fingerprint, principal);
    lines.push(`${principal} namespaces="${NAMESPACE}" ${key.line}\n`);
  }

  return { effective, effectiveText: lines.join(''), revoked, localRevoked };
}

function rejected(reason) {
  return { outcome: 'rejected', reason };
}

// Section 5.1: check names, modes, and sizes before parsing any message bytes.
function checkFiles(relativePath, message, signature) {
  if (!relativePath.endsWith('.md') || !MESSAGE_ID.test(relativePath.slice(0, -3))) {
    return 'bad-name';
  }
  if (message.mode !== '100644' || (signature && signature.mode !== '100644')) return 'not-regular';
  if (!signature) return 'no-signature';
  if (message.bytes.length > 16384 || signature.bytes.length > 8192) return 'too-large';
  return null;
}

function utcMillis(value) {
  if (!UTC_TIME.test(value)) return NaN;
  const ms = Date.parse(value);
  return Number.isFinite(ms) && new Date(ms).toISOString() === value.replace(/Z$/u, '.000Z')
    ? ms
    : NaN;
}

function field(line, key) {
  const prefix = `${key}: `;
  return line?.startsWith(prefix) ? line.slice(prefix.length) : '';
}

// Sections 4 and 5.2: parse the frozen envelope without interpreting a future version's suffix.
function parseEnvelope(bytes) {
  let text;
  try {
    text = UTF8.decode(bytes);
  } catch {
    return null;
  }
  const lines = text.split('\n');
  if (lines.length < 7 || lines.slice(0, 6).some(line => line.includes('\r'))) return null;

  const versionText = field(lines[0], 'relevo');
  if (!MESSAGE_VERSION.test(versionText)) return null;
  const version = Number(versionText);
  const mailbox = field(lines[1], 'mailbox');
  const from = field(lines[2], 'from');
  const to = field(lines[3], 'to');
  const id = field(lines[4], 'id');
  const expires = utcMillis(field(lines[5], 'expires'));
  if (version < 2 || !MAILBOX_ID.test(mailbox) || !PRINCIPAL.test(from) ||
      !PRINCIPAL.test(to) || !MESSAGE_ID.test(id) || !Number.isFinite(expires)) return null;

  return { version, mailbox, from, to, id, expires, lines };
}

// Sections 4 and 5.3: verify the original bytes, then classify an unsuccessful verification.
function verifySignature(message, signature, from, trust, paths) {
  if (!signature.subarray(0, SIGNATURE_START.length).equals(SIGNATURE_START)) {
    return rejected('bad-signature');
  }
  writeFileSync(paths.signature, signature);
  const signatureArgs = ['-n', NAMESPACE, '-s', paths.signature];
  const verified = sshKeygen([
    '-Y', 'verify', ...signatureArgs, '-I', from, '-f', paths.effective, '-r', paths.revoked,
  ], message);
  const trusted = verified.status === 0;
  const checked = trusted ? verified : sshKeygen(['-Y', 'check-novalidate', ...signatureArgs], message);
  if (checked.status !== 0) return rejected('bad-signature');

  const fingerprint = checked.stdout.match(FINGERPRINT)?.[1];
  if (!fingerprint) throw new Error('Could not read signing key fingerprint');
  if (trusted) return { fingerprint };
  if (trust.revoked.has(fingerprint)) return rejected('revoked');
  const principal = trust.effective.get(fingerprint);
  if (!principal) return { outcome: 'held', reason: null, fingerprint };
  return rejected(principal === from ? 'bad-signature' : 'wrong-signer');
}

// Section 5.4: check the local revocation list independently of OpenSSH.
function checkLocalRevocation(fingerprint, trust) {
  return trust.localRevoked.has(fingerprint) ? 'revoked' : null;
}

// Section 5.5: bind the signed envelope to the receiver and the exact mailbox path.
function checkAddress(envelope, path, receiver) {
  if (envelope.to !== receiver.me) return 'not-for-me';
  if (envelope.mailbox !== receiver.mailbox_pin) return 'other-mailbox';
  if (path !== `msg/${envelope.to}/${envelope.id}.md`) return 'id-mismatch';
  return null;
}

// Section 5.2: a receiver's floor rejects older formats after the envelope parses.
function checkMinFormat(envelope, minFormat) {
  return minFormat !== undefined && envelope.version < minFormat ? 'below-min-format' : null;
}

// Section 5.6: decide newer formats without parsing their remaining fields.
function checkNewerVersion(envelope, now) {
  if (envelope.version <= 3) return null;
  if (now >= envelope.expires) return { outcome: 'expired', reason: null };
  return { outcome: 'newer', reason: null };
}

// Sections 4 and 5.7: parse the version 2 fields only after authenticating the envelope.
function parseVersionTwo(lines) {
  const created = utcMillis(field(lines[6], 'created'));
  if (!Number.isFinite(created) || !lines[7]?.startsWith('level: ') ||
      lines[7].includes('\r')) {
    return rejected('bad-header');
  }

  let separatorIndex = 8;
  if (lines[8]?.startsWith('re: ')) {
    if (!MESSAGE_ID.test(field(lines[8], 're'))) return rejected('bad-header');
    separatorIndex += 1;
  }
  if (lines[separatorIndex] !== '---') return rejected('bad-header');

  const level = field(lines[7], 'level');
  if (level !== 'notify' && level !== 'suggest') return rejected('bad-level');
  return { created, body: lines.slice(separatorIndex + 1).join('\n') };
}

// Sections 4.1 and 5.7: version 3 has only `created` and `---` in the clear, then the armor.
function parseVersionThree(lines) {
  const created = utcMillis(field(lines[6], 'created'));
  if (!Number.isFinite(created) || lines[7] !== '---') return rejected('bad-header');

  const armor = lines.slice(8);
  const last = armor.length - 1;
  if (armor.length < 4 || armor[0] !== ARMOR_BEGIN || armor[last - 1] !== ARMOR_END ||
      armor[last] !== '' || !armor.slice(1, last - 1).every(line => ARMOR_LINE.test(line))) {
    return rejected('bad-ciphertext');
  }
  return { created, armor: armor.join('\n') };
}

// Section 5.8: validate creation skew and lifetime before checking expiry.
function checkTimes(created, expires, now) {
  if (created - now > FIVE_MINUTES) return rejected('future-created');
  if (expires <= created || expires - created > THIRTY_DAYS) return rejected('bad-expiry');
  return null;
}

// Section 5.9: decide expiry or acceptance after all version 2 checks pass.
function decideVersionTwo(message, expires, now) {
  if (now >= expires) return { outcome: 'expired', reason: null };
  return { outcome: 'accepted', reason: null, body: cleanBody(message.body) };
}

// Section 5.10: decrypt with the receiver's key, or decide why it cannot be decrypted.
function decryptVersionThree(armor, paths) {
  if (!paths.decryptKey) return { outcome: 'locked', reason: null };
  const publicKey = sshKeygen(['-y', '-P', '', '-f', paths.decryptKey]);
  if (publicKey.status !== 0 || !DECRYPT_KEY_TYPES.has(publicKey.stdout.split(' ')[0])) {
    return { outcome: 'locked', reason: null };
  }

  const result = age(['-d', '-i', paths.decryptKey], armor);
  if (!result) return { outcome: 'locked', reason: null };
  if (result.status === 0) return { sealed: result.stdout };
  const errors = result.stderr.toString('utf8').split('\n');
  return rejected(errors.includes(NO_MATCHING_IDENTITY) ? 'not-for-my-key' : 'bad-ciphertext');
}

// Sections 4.1 and 5.11: parse the sealed text and bind it to the signed envelope.
function parseSealed(sealed, envelope) {
  const nul = sealed.indexOf(0);
  if (nul !== -1 && sealed.subarray(nul).some(byte => byte !== 0)) return rejected('bad-sealed');
  let text;
  try {
    text = UTF8.decode(nul === -1 ? sealed : sealed.subarray(0, nul));
  } catch {
    return rejected('bad-sealed');
  }

  const lines = text.split('\n');
  const mailbox = field(lines[1], 'mailbox');
  const from = field(lines[2], 'from');
  const to = field(lines[3], 'to');
  const id = field(lines[4], 'id');
  let separatorIndex = 6;
  if (lines[6]?.startsWith('re: ')) {
    if (!MESSAGE_ID.test(field(lines[6], 're'))) return rejected('bad-sealed');
    separatorIndex += 1;
  }
  // "Five well-formed header lines": `key: value`, a lowercase key, a value of printable
  // ASCII without spaces. Whether they are the right lines is the binding check below.
  if (lines.length < separatorIndex + 1 || lines.slice(0, separatorIndex).some(line => line.includes('\r')) ||
      !lines.slice(0, 5).every(line => /^[a-z]+: [!-~]+$/.test(line)) || !lines[5].startsWith('level: ') ||
      lines[separatorIndex] !== '---') {
    return rejected('bad-sealed');
  }

  if (lines[0] !== 'relevo: 3' || mailbox !== envelope.mailbox || from !== envelope.from ||
      to !== envelope.to || id !== envelope.id) return rejected('sealed-mismatch');
  const level = field(lines[5], 'level');
  if (level !== 'notify' && level !== 'suggest') return rejected('bad-level');
  return { body: lines.slice(separatorIndex + 1).join('\n') };
}

// Section 6.4: preserve tabs, line feeds, and all other permitted body characters.
function cleanBody(body) {
  return body.replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060\u2066-\u2069\ufeff\u{e0000}-\u{e007f}]/gu, '');
}

function verifyMessage(relativePath, file, signature, receiver, now, trust, paths) {
  const fileError = checkFiles(relativePath, file, signature);
  if (fileError) return rejected(fileError);
  const envelope = parseEnvelope(file.bytes);
  if (!envelope) return rejected('bad-envelope');
  const floorError = checkMinFormat(envelope, receiver.min_format);
  if (floorError) return rejected(floorError);
  const signer = verifySignature(file.bytes, signature.bytes, envelope.from, trust, paths);
  if (signer.outcome) return { outcome: signer.outcome, reason: signer.reason };
  const revoked = checkLocalRevocation(signer.fingerprint, trust);
  if (revoked) return rejected(revoked);
  const addressError = checkAddress(envelope, file.path, receiver);
  if (addressError) return rejected(addressError);

  const envelopeOutcome = checkNewerVersion(envelope, now);
  if (envelopeOutcome) return envelopeOutcome;
  if (envelope.version === 2) {
    const message = parseVersionTwo(envelope.lines);
    if (message.outcome) return message;
    const timeOutcome = checkTimes(message.created, envelope.expires, now);
    if (timeOutcome) return timeOutcome;
    return decideVersionTwo(message, envelope.expires, now);
  }

  const message = parseVersionThree(envelope.lines);
  if (message.outcome) return message;
  const timeOutcome = checkTimes(message.created, envelope.expires, now);
  if (timeOutcome) return timeOutcome;
  if (now >= envelope.expires) return { outcome: 'expired', reason: null };
  const decrypted = decryptVersionThree(message.armor, paths);
  if (decrypted.outcome) return decrypted;
  const sealed = parseSealed(decrypted.sealed, envelope);
  if (sealed.outcome) return sealed;
  return { outcome: 'accepted', reason: null, body: cleanBody(sealed.body) };
}

function readVector({ receiver, mailbox }) {
  const files = new Map(mailbox.files.map(file => [file.path, {
    path: file.path,
    mode: file.mode,
    bytes: Buffer.from(file.base64, 'base64'),
  }]));
  const trust = establishTrust(receiver, files);
  const messages = Object.create(null);
  if (!trust) return { halt: true, messages };

  const now = utcMillis(receiver.now);
  if (!PRINCIPAL.test(receiver.me ?? '') || !Number.isFinite(now)) {
    throw new Error('Invalid receiver principal or time');
  }
  if (receiver.min_format !== undefined && !Number.isInteger(receiver.min_format)) {
    throw new Error('Invalid receiver format floor');
  }
  if (receiver.decrypt_key !== undefined && typeof receiver.decrypt_key !== 'string') {
    throw new Error('Invalid receiver decryption key');
  }

  const directory = mkdtempSync(join(tmpdir(), 'relevo-verify-'));
  try {
    const paths = {
      effective: join(directory, 'allowed_signers'),
      revoked: join(directory, 'revoked_keys'),
      signature: join(directory, 'message.sig'),
      decryptKey: receiver.decrypt_key === undefined ? null : join(directory, 'decrypt_key'),
    };
    if (paths.decryptKey) writeFileSync(paths.decryptKey, receiver.decrypt_key, { mode: 0o600 });
    writeFileSync(paths.effective, trust.effectiveText);
    writeFileSync(paths.revoked, Array.from(trust.revoked.values(), key => `${key}\n`).join(''));

    const prefix = `msg/${receiver.me}/`;
    for (const [path, file] of files) {
      if (!path.startsWith(prefix) || path.endsWith('.sig')) continue;
      const signature = files.get(`${path.slice(0, -3)}.sig`);
      messages[path.slice(prefix.length)] = verifyMessage(
        path.slice(prefix.length), file, signature, receiver, now, trust, paths,
      );
    }
    return { halt: false, messages };
  } finally {
    rmSync(directory, { recursive: true, force: true });
  }
}

try {
  const vector = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  process.stdout.write(`${JSON.stringify(readVector(vector))}\n`);
} catch {
  process.stderr.write('Could not verify the Relevo vector.\n');
  process.exitCode = 1;
}
