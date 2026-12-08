# Encryption (v2.0.0) — design

Status: draft for approval · 2026-12-07

## Intent

PyChatter exists so chats don't go through someone else's servers. Today two gaps remain:

1. **On disk:** `chat_app.db` is plain SQLite. The lock screen only hides the window (decision D1 in
   `docs/superpowers/plans/2026-12-07-lock-screen.md`); anyone with the file can read every message.
2. **On the wire:** messages are plain UTF-8 over TCP (`chatter/network.py`). Anyone on the path can read
   them, and anyone can forge a message by sending from a known IP.

v2.0.0 closes both: the **lock password** encrypts the local history, and a **per-connection password**
(agreed between the two people, out of band) encrypts messages between them.

## Goals

- Message text, nicknames and connection passwords are encrypted at rest under a key only the lock
  password can unlock.
- Messages to and from a connection that has a password are encrypted and authenticated on the wire.
- Nothing ever crashes or loses a message because of a wrong or missing password: it fails gracefully
  with a clear, fixable message.
- Changing either password never makes past chats unreadable.
- It is obvious at a glance which connections are not encrypted.

## Non-goals

- Compatibility with v1.x peers or v1.x reading a v2 database ("we do not need to worry about older versions").
- Forward secrecy, or resistance to offline guessing of a captured message beyond a slow key derivation
  and strong password rules (accepted trade-off, see Approaches).
- Hiding metadata: IPs, ports, timestamps, colors, message direction/status stay readable in the DB and
  on the wire (lengths, who talks to whom, when).
- Protecting against malware or someone using the unlocked app; keys live in memory while the app runs,
  including while the lock screen is up (it is still a privacy screen in that state).

## Anti-goals (failure even if it "works")

- A wrong password, a peer who changed theirs first, or a corrupt row crashes the app, blocks the UI,
  or silently drops a message.
- A user ends up believing a chat is encrypted when it isn't.
- Changing a password strands old history.

## Approaches considered (user picked A + 1)

**At rest**

- **A. Encrypt sensitive columns with a random data key wrapped by the lock password — picked.**
  Keeps SQLite and every query that filters or sorts on IP/port/timestamp. Uses `cryptography`
  (already installed in the dev venv, 51.0.1; good Windows wheels). Metadata stays visible (non-goal).
- B. Whole-file encryption (SQLCipher). Hides metadata too, but needs a compiled add-on with patchy
  Windows support; if it breaks, the app breaks.

**On the wire**

- **1. Each message sealed with a key derived from the connection password — picked.** Keeps the
  one-connection-per-message, send-and-close protocol. A failed decryption is exactly the graceful
  "invalid decryption" case. Weaknesses accepted by the user: captured traffic allows offline password
  guessing (mitigated by scrypt + the password rules), and no forward secrecy (a leaked password exposes
  recorded past traffic).
- 2. Password-authenticated key exchange per message (e.g. SPAKE2/CPace + X25519). Removes both weaknesses
  but turns every send into a two-way handshake and relies on less-proven libraries. Possible later.

## Decisions made with the user

- **Lock password encrypts the local DB**; a **connection password** per connection encrypts to/from that person.
- **Connection passwords are optional.** A connection without one sends and receives plain text as today,
  but **flashes red, 2 s on / 2 s off,** in the Connections list.
- **Status badge next to the Lock button:** a green lock + `All chats encrypted` when every connection has a
  password; a red biohazard + `Some chats NOT encrypted` (one space after the icon, like the lock),
  flashing in sync with the red rows, otherwise. Icons are drawn (not emoji) so they render on every theme.
- **Graceful failure:** a message that can't be decrypted shows, in the sender's color,
  `name: [invalid decryption, right-click the user]`. Right-click a connection → **Set Password…** to
  enter the password for that user.
- **Password rules (connection and lock passwords):** at least 12 characters, at least one uppercase, one lowercase,
  one digit and one symbol, printable ASCII only.
- **Forgotten lock password:** a reset is possible but **scrambles all chat history permanently**; the user
  is warned before it happens.
- **Changing passwords keeps history readable** (see "Changing passwords").
- **All Logs Combined** is a real first row in the Connections list (it replaces the hidden
  "click again to show all").
- **Clean start, no migration:** v2.0.0 starts with a fresh database and requires a new lock password that
  meets the rules above. v1.x history is not carried over.
- **Version 2.0.0** (breaking: wire format and DB format). README gets a "Changes in 2.0.0" section.

## Design

### Crypto building blocks (`chatter/crypto.py`, new, pure: no DB or GUI)

- AEAD: **AES-256-GCM** (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`), 12-byte random nonce per
  encryption, 16-byte tag.
- KDF: **scrypt** (`hashlib.scrypt`, same as `chatter/auth.py`), n=2^15, r=8, p=1, 32-byte key, 16-byte salt.
- `seal(key, plaintext: bytes, aad: bytes) -> bytes` = nonce ‖ ciphertext‖tag; `open_(key, blob, aad)` raises
  a single `DecryptionError` for any failure (bad tag, short blob, wrong key).
- Field format in the DB: text `"e1:" + base64(nonce ‖ ct‖tag)`. AAD = the column's name plus the row's
  identity, so a value can't be moved to another column or row by someone who can edit the file
  *(builder-check call)*: connections → `b"connections.<col>|<ip>:<port>"`; messages →
  `b"messages.<col>|<timestamp>|<ip>:<port>|<direction>"`. Connections can't be edited in place (only
  deleted and re-added), so binding ip:port costs nothing; a retried message that moves to the
  connection's port is re-encrypted.
- `validate_password(pw, confirm) -> str | None`: the rules above, used for both connection and lock
  passwords (replaces `auth.validate_new_password`). "Printable ASCII" =
  characters 0x20–0x7E; a symbol is any of `string.punctuation`; space is allowed but doesn't count as a symbol.

### At rest

**Keys.** On first use a random 32-byte **data key** is generated. It is wrapped (AES-GCM) under
scrypt(lock password, salt) and stored in `settings` as `db_key` =
`scrypt$n$r$p$<salt b64>$<wrapped b64>`. A correct password = a successful unwrap; this replaces the
`lock_password_hash` setting. The unwrapped data key is held by a
`Vault` object in memory from unlock until the app exits; it is never written to disk.

**Encrypted columns.** `messages.message`, `connections.nickname`, `connections.password` (new),
`messages.payload` (new, see "Graceful failure"). Everything else stays plain. `ChatStore` does the
encryption/decryption itself when given a `Vault`; callers keep working with `Message` / `Connection`
plaintext objects. A row that fails to decrypt reads as `[unreadable]` (message text) or `""` (nickname,
password) and never raises out of the store.

**Unreadable is not "no password"** *(builder-check call)*: a connection whose stored password fails to
decrypt is in a third state, `password_unreadable`. Sends to it are **blocked** with "Can't read the saved
password for <name>: right-click the user and set it again"; it flashes red and counts as not encrypted
for the badge. It never falls back to plain text.

**Startup order changes.** Today `ChatApp.__init__` reads connections, colors and messages before the
lock screen is unlocked (`pychatter.py` builds the app, then calls `lock.start()`). In v2 the app builds
its widgets locked and **loads data only after the first unlock** (LockScreen gets an `on_unlock`
callback). Before the first unlock: no refresh, no repair_colors, no reading nicknames; the server can't
be started (its button is behind the lock screen). After later re-locks the vault stays open, so the
server keeps receiving and saving while locked, as today.

**Clean start from v1.x (no migration).** At startup, if `chat_app.db` exists but has no `db_key`
setting and holds any v1 data (a `lock_password_hash` setting, messages or connections), it is **renamed**
to `chat_app-v1-unencrypted.db` (never deleted: deleting a user's history unasked is not ours to do) and a
fresh `chat_app.db` is created. The create-password view then says once: "PyChatter 2.0 starts with a new,
encrypted history. Your old, unencrypted history was moved to chat_app-v1-unencrypted.db; delete that file
if you don't need it." *(Builder call: rename rather than delete.)* `db_key` is created together with
the lock password.

**Changing the lock password** (Settings > Lock Settings…): unwrap with the current password, re-wrap the
same data key under the new one. Instant; history stays readable.

**Forgotten lock password.** The lock view gets a **Forgot password?** link. It explains that resetting
**permanently scrambles all chat history**, nicknames and connection passwords, and needs a typed
confirmation (`RESET`). Reset deletes all messages, clears every connection's nickname and password
(IPs, ports and colors stay), deletes `db_key`, and goes to the create-password view. The README's SQL
reset command is replaced by this.

**Lock password rules.** The same rules as connection passwords (12+ characters, upper, lower, digit,
symbol, printable ASCII), for creating and for changing it. The create view and Lock Settings show the
rules as a hint.

### On the wire

**Format.** A v2 encrypted message is the bytes
`b"PCE2" ‖ salt(16) ‖ nonce(12) ‖ ciphertext‖tag`, sent and closed exactly like today. AAD = `b"PCE2" ‖ salt`.
Anything not starting with `PCE2` is treated as a plain-text message.

**Key.** key = scrypt(connection password, salt). Each connection gets a random **send salt** when its
password is set (stored with it); the receiver derives with the salt in the message. Derived keys are
cached in memory per (connection, salt) so scrypt runs once per salt, not per message. Derivation and
encryption run on the send worker thread / server handler thread, never the Tk thread.

**Plaintext inside.** JSON `{"v": 2, "id": "<32 hex random>", "ts": <sender unix seconds>, "text": "..."}`.
The `id` defeats replays and reflection: every id sent or received is remembered (table
`seen_ids(id TEXT PRIMARY KEY, at TEXT)`, pruned after 30 days) and a repeat is dropped with a grey notice
`Ignored a repeated message from <name>`. This also stops an attacker bouncing your own encrypted message
back at you (same key in both directions). *(Builder-check call)* so a replay can't come back after the
pruning: a message whose `ts` is more than 30 days old is dropped with the notice
`Ignored an old (replayed?) message from <name>`. Future timestamps are accepted (clock skew between
friends' PCs isn't a security problem at this scale). The log still shows the receiver's time, as today.

**Who sent it.** As today, incoming messages arrive from an ephemeral port, so the sender is found by
IP. The receiver tries the password of every connection with that IP (usually one); the first that
authenticates wins and the message is saved under that connection's port.

**Sending.** To a connection with a password: encrypt. Without one: plain text, as today.

### Changing passwords

- **Lock password:** re-wraps the data key (see At rest). History stays readable.
- **Connection password:** history is stored under the data key, never under a connection password, so
  it stays readable. On the wire the two people change it one after the other, so for a while they
  disagree. *(Builder-check call, to meet "never silently drops a message")*: each connection keeps its
  **previous password** (one, encrypted like the current one, column `connections.old_password`) for
  **receiving only**. Incoming messages and retries try the current password, then the previous one.
  Sending always uses the current one. The previous password is forgotten when a message from that
  connection authenticates under the current password (the peer has switched) or when the user removes
  the password. Messages sealed with even older passwords become `undecrypted` and open if the user
  ever enters that password again.

### Graceful failure

| Incoming | Result in the log |
|---|---|
| `PCE2`, a connection with this IP has the right (current or previous) password | normal line |
| `PCE2`, no connection with this IP has a password, or none authenticates | `name: [invalid decryption, right-click the user]` in the sender's color (name = nickname or IP) |
| `PCE2` from an IP that isn't a connection | `ip: [invalid decryption, add this IP as a connection]` |
| Plain text, a connection with this IP has a password | `name: text  (not encrypted)` |
| Plain text, no password set | normal line (the connection already flashes red) |
| Repeated `id`, or `ts` older than 30 days | dropped, grey notice |

An undecryptable message is saved with status `undecrypted` and its raw bytes in `messages.payload`
(encrypted at rest like everything else). When the user sets or changes the password for a connection,
every `undecrypted` message from that IP is retried; the ones that now open become normal messages.
Nothing is ever deleted for failing to decrypt.

Outgoing sends to a peer whose password differs succeed at the TCP level; the failure shows on the
peer's side. (There is no reply channel to report it back.)

### UI

- **Connections list** (`chatter/connection_list.py`):
  - Row 0 is always **All Logs Combined** (theme text color, never hidden by search, not part of the
    right-click menu). Selecting it = today's `None` selection. Clicking a selected connection again
    still returns to it. Hint text becomes `Right-click for options`.
  - Connections without a password alternate their text between their color and the theme's danger red
    (inked for readability) every 2 s.
  - Right-click menu: Rename…, **Set Password…**, Color ▸, separator, Delete Connection….
- **Set Password dialog** (new, in `Dialogs` so locking closes it): password + confirm (masked), the rules
  as a hint, live error text. Empty both fields + Save = remove the password, after a confirm saying the
  chat will no longer be encrypted. Saving triggers the retry of undecrypted messages.
- **Status badge** in the log header after **Lock**: a small Canvas icon + label. Green lock +
  `All chats encrypted`, or red biohazard + `Some chats NOT encrypted` flashing on the same 2 s timer as
  the rows (one shared timer in the app). With zero connections it shows the green state.
- **Lock view**: `Forgot password?` link (see above). The "chat history is not encrypted" hint on the
  create view becomes "Your chat history is encrypted with this password. If you forget it, the history
  can't be recovered."
- **Add Connection** row: unchanged (no password field); passwords are set from the right-click menu.

### Files touched (expected)

New: `chatter/crypto.py`, `chatter/vault.py` (data key wrap/unwrap/rewrap),
`chatter/password_dialog.py`, `chatter/encryption_badge.py`, tests for each.
Changed: `storage.py` (vault-aware columns, new columns, seen_ids), `network.py`/`messaging.py`
(framing, encrypt/decrypt off the Tk thread), `lock_screen.py`/`lock_settings.py`/`auth.py`
(vault instead of hash, reset), `app.py` (load after unlock, badge, flash timer, retry), `connection_list.py`,
`connections.py`, `pychatter.py` (v1 database set aside), `connect_help.py` (step about agreeing a password), `config.py` (2.0.0),
`requirements.txt` (add `cryptography`), README.

## Left to the builder

- Exact scrypt parameters if 2^15 is too slow on the test machine (keep ≥ 2^14); exact icon drawing;
  whether derived-key caching lives in `crypto.py` or `messaging.py`; how the flash timer is shared
  between the list and the badge; test structure.

## Open questions

None. Answered after the builder check: lock passwords follow the 12+ character rules, and v2.0.0 starts
with a clean database (no migration).
