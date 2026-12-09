# Privacy at rest, Erase everything, auto-delete and keep (v2.6.0) — design

Status: approved in conversation · 2026-12-08 (forgotten-password reset: option A)

## Intent

Someone who copies `chat_app.db` without the lock password must not learn **who** you talk to or **when**.
Today message text, nicknames and connection passwords are encrypted with the data key the lock password
protects, but contacts' addresses, ports and colours, and every message's time, direction, contact, sender IP
and port, plus the recent message ids and their times, are stored readable. That is enough to line the file up
against ISP or relay logs. This release encrypts all of it, and adds three controls over what exists at all:
**Erase everything**, **per-contact auto-delete**, and **keep this message**.

## Decisions (user)

- Encrypt all who/when metadata at rest, under the existing lock-password-protected data key.
- **Approach 1** (below): every sensitive column moves into per-row encrypted data; one keyed fingerprint column
  lets the app find a contact's rows without storing the address.
- **Erase everything**: available **only while unlocked**; **option B** — wipe contacts, history, saved
  connection passwords, settings and the old v1 backup file, destroy the old data key, and keep the lock password
  (with a fresh, empty data key). Anyone who later forces the lock password finds an empty app.
- **Auto-delete per contact**, "after X days", unique for each contact, from the menus, with a way to set it for
  all contacts.
- **Keep — never auto-delete** on individual messages.
- No decoy/duress password (rejected: a disk copy taken first defeats it; legal risk).
- **Forgotten-password reset (option A):** contacts are lost too. With every contact field encrypted under the
  key the old password protected, a reset wipes contacts, history, seen ids and saved passwords; settings stay
  (theme, fonts, port, divider, idle minutes); the user then creates a new lock password as today, which wraps a
  fresh data key. The lock screen's reset wording says contacts will be removed as well. Nothing who/when ever
  stays readable.

## Approaches

1. **Encrypted row data + one fingerprint column (picked).** Each `messages` row keeps only a row id, a keyed
   fingerprint of its contact's address, and one encrypted blob holding everything else (time, direction, sender
   IP, port, contact address, status, text, the received frame, the keep flag). Each `connections` row keeps a
   row id, a keyed fingerprint of its key (for uniqueness) and one encrypted blob (address, port, colour,
   nickname, passwords, send salt, auto-delete days). Rows are ordered by row id, which already follows the
   order messages were saved. A one-time conversion runs at the first unlock after upgrading.
2. Encrypt the whole database file (SQLCipher). Rejected: an extra native library that is awkward to install on
   Windows.
3. Encrypt only timestamps. Rejected: contacts' addresses stay readable.

What still shows without the password: the number of contacts and messages, rough sizes, and which rows belong
to the same (unnamed) contact. Not who, when or what.

## Design

### Keys
- The data key (32 bytes, wrapped by the lock password as today) stays the root. Two sub-keys are derived from
  it with HKDF-SHA256 (distinct `info` labels): an **encryption key** for row blobs and an **index key** for
  fingerprints. (My call: separating them keeps the fingerprint key from ever being the AEAD key.)
- **Fingerprint** = first 16 bytes of HMAC-SHA256(index key, label + value), hex. Labels keep the uses apart:
  `peer|<address>`, `conn|<key>`, `seen|<message id>`.

### Schema (new tables, built by the conversion)
- `connections2 (id INTEGER PRIMARY KEY, fp TEXT UNIQUE, data TEXT)` — `fp` = fingerprint of the connection key;
  `data` = encrypted JSON of all fields. The AAD binds each blob to its table and its row (e.g. table name +
  fingerprint + a per-row identifier), so blobs can't be swapped between rows or tables; how the row is
  identified in the AAD (row id assigned first, or a random per-row value) is the builder's call.
- `messages2 (id INTEGER PRIMARY KEY, peer_fp TEXT, data TEXT)` with an index on `peer_fp`.
- `seen2 (fp TEXT PRIMARY KEY, data TEXT)` — `data` = encrypted "seen at" time.
- `settings` stays as it is (theme, fonts, ports, divider width, idle minutes and the wrapped key are not
  who/when data), except the new "unknown senders auto-delete days" setting.
- After a successful conversion the old tables are dropped and the file is rewritten (`secure_delete` + VACUUM)
  so the old readable values don't linger in free pages.

### Conversion (one time, at the first unlock after upgrading)
- Detects old-format tables; converts every row inside one transaction; drops the old tables; VACUUMs. If it
  fails, nothing changes and the app keeps working on the old tables until the next unlock (an error notice in
  the log). Legacy contact rows (2.4.0 tolerance) convert as they are.
- Before the first unlock the app reads nothing (as today); the server starts only at unlock (2.2), so nothing
  needs writing before the key is available.
- Shows a short "Securing your history…" notice in the log; for typical histories it takes well under a second.

### Reading and writing
- All storage methods keep their current signatures and behaviour; lookups by contact use the fingerprint;
  "newest N" uses row id order. Undecrypted frames, peer re-filing on retry, Delete Logs, search (v2.5) and the
  hostname matching (2.4) keep working.
- Decrypting every poll must stay cheap: cache decrypted contacts (invalidated on any write) and decrypted
  message rows by id (bounded) — builder's call on the exact cache.

### Auto-delete
- Each contact has **Auto-delete after: Never / N days** (N = 1–3650), default Never, stored in its encrypted
  row. Messages from unknown senders have their own setting (default Never).
- **Right-click a contact → Auto-delete…** opens a small dialog for that contact (Never, or a number of days).
- **Settings → Auto-delete…** lists every contact with its value, an **Unknown senders** line, and a **Set all
  to …** control.
- Runs at unlock (after any conversion) and every hour while the app runs (also behind the lock screen — the
  key stays in memory there, as for receiving). A run deletes that contact's messages older than N days by the
  message time, **except kept messages**, then scrubs (secure_delete is on). It never blocks the window for more
  than about a tenth of a second (chunked or off the Tk thread — builder's call).
- The log shows one notice per run that deleted something ("Auto-delete removed 12 old messages").

### Keep
- **Right-click a message in the log → Keep (never auto-delete)** toggles the flag (stored inside the row's
  encrypted data). Kept messages show a small mark before the name (e.g. ★ in the theme's text colour).
- Delete Logs and Erase still remove kept messages; Delete Logs' confirmation says how many kept messages it will
  delete ("…including 3 kept messages").

### Erase everything
- **Settings → Erase everything…**, available only while unlocked (no-op while locked, like the other dialogs).
- Dialog: what will be erased (contacts, history, saved passwords, settings, the old unencrypted v1 backup if
  present), what stays (the lock password), a **lock password** field, and a red **Erase** button. Wrong password →
  error in the dialog, nothing happens.
- On confirm: generate a new data key and wrap it with the (verified) lock password; in one transaction delete
  all contacts, messages, seen ids and settings except the wrapped key and the idle-lock minutes; write the new
  wrapped key; then `secure_delete` + VACUUM; delete `chat_app-v1-unencrypted*.db` next to the database; clear
  everything in memory (key ring, resolver cache, log, list, search boxes, draft, Up history, recipient); the
  server keeps running on the default port (settings were reset). Then a notice: "Everything was erased."
- The dialog explains, in one line, that on SSDs fragments of old data can survive inside the drive but can't
  be read without the destroyed key; an optional **Also change my lock password** checkbox lets you set a new
  password in the same step (my call: old copies of the wrapped key protected by your current password could
  survive on an SSD; changing the password closes that gap).

### Details settled after the builder check (my calls)
1. **Conversion failure:** the transaction rolls back and nothing is written in the old readable format. The
   app shows "Couldn't secure your history: <error>. Free some disk space and unlock again." and stays on the
   lock screen; the next unlock retries. No dual-format operation. (Failures are rare: a full disk or a damaged
   file.)
2. **Which auto-delete rule applies to a message:** the same rule the log uses to name it — the contact whose key
   is `format_key(peer, port)`, else the first contact (by id) with that address, else **Unknown senders**.
   Messages left from a deleted contact therefore follow the Unknown senders setting. Rows are grouped by the
   peer fingerprint, like Delete Logs.
3. **Seen ids:** pruning decrypts the stored times (the table holds at most ~30 days of ids, so this is cheap);
   the prune cadence is unchanged. A 128-bit fingerprint is ample. Auto-delete never touches seen ids (replay
   protection has its own 30-day window); Erase clears them with everything else.
4. **Order:** rows display in save order (row id). Messages are saved in arrival / send-completion order, so
   this matches today's display; tests that asserted timestamp order are updated.
5. **Erase while running:** Erase stops the server first and drops queued, not-yet-saved events (as the
   forgotten-password reset already does), runs the erase, then starts the server again on the default port.
   Settings wiped: theme, font sizes, server port, divider width, the v1-backup note — everything except the
   wrapped key and the idle-lock minutes. "Also change my lock password" wraps the new key with fresh salt and
   the current scrypt parameters (`Vault.wrap`).
6. **Versions:** log search ships as 2.5.0; this ships as 2.6.0 on top of it.

### README
- Privacy section: what is now encrypted on disk and what still shows (counts and sizes); Erase; auto-delete;
  keep. "Changes in 2.6.0", "Working now" / "What's next". Version 2.6.0.

## Non-goals
- No decoy password; no change to the wire format, the network, the lock screen flow, or relay plans.
- Not hiding counts or sizes of rows on disk.
- No per-message manual delete (only Delete Logs for a contact, auto-delete and Erase).

## Left to the builder
- AAD layout per table and how the row id is bound; the caches; chunking the auto-delete run.
- Test strategy for the conversion (build real old-format databases, including legacy rows and undecrypted
  messages, convert, compare every value).
