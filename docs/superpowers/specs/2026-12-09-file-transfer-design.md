# Send files (v2.7.0) — design

Status: draft for approval · 2026-12-09 (builder check done; user answers on Delete file and notices folded in)

## Intent

Send photos, screenshots and other files to a contact, directly, encrypted end to end like messages, and keep
them as private on disk as messages are since 2.6.0 (encrypted under the lock password, covered by auto-delete,
Keep, Delete Logs and Erase). Mostly photos and screenshots; files of various sizes, up to a few GB.

## Decisions (user)

- **Files live in the conversation.** A file is a line in the log at the moment it was sent. Images
  (photos, screenshots) show a thumbnail inline; clicking opens the full image. Other files (.mp4, .tgz, …) get
  **Save as…**. No separate "file transfer" area.
- **Storage option 1:** received files are stored encrypted in a `files` folder next to `chat_app.db`, each with
  its own random key kept inside its message row. Not inside the database (multi-GB scrubs/VACUUMs), not
  plaintext in Downloads (outside the lock password, auto-delete and Erase).
- **Accepting:** files up to a size limit (default 200 MB, changeable in Settings) download automatically,
  unless they wouldn't fit on the disk; bigger files wait for **Accept / Decline** on their line.
- **At most 10 automatic downloads per contact per day** (the allowance refills each day). From the 11th file
  that day, every file from that contact waits for Accept, whatever its size. Accepting by hand doesn't reset
  the count.
- Only contacts with a connection password can send or receive files; senders who aren't contacts are refused.
- **Delete file, any file, any time:** right-click a file line → **Delete file** removes the stored file
  (received, or a sender's stored screenshot) and keeps the line, which then reads `deleted`. Works on kept (★)
  files too, after a confirmation. On a file still waiting or transferring it also declines / cancels it (which
  tells the other side, like Decline and Cancel do).
- **Keep any file any time:** right-click → **Keep (never auto-delete)** works on file lines exactly as on
  messages.
- **The other side is told only about your own Decline, Cancel or Delete file on a pending / in-progress
  file.** Auto-delete, Delete Logs, Erase and Forgot password? never send anything; the sender's line goes quiet
  and shows `not accepted` after 30 days.
- **No older peers or histories to support:** everyone sending files runs 2.7.0; no compatibility with 2.6.x
  clients is needed.

## What it looks like

```
→ 77something: 📎 beach.jpg · 2.4 MB
     [ thumbnail ]                          click: viewer window
  1977Mustang: 📎 trip.mp4 · 1.8 GB · Accept  Decline
  1977Mustang: 📎 logs.tgz · 40 MB · receiving 63% · Cancel
  1977Mustang: 📎 notes.pdf · 380 KB · Save as…
→ 1977Mustang: 📎 big.iso · 3.1 GB · waiting for 1977Mustang to accept · Cancel
```

- The line reads like a message line (arrow, name in the contact's colour, ★ when kept) followed by 📎, the file
  name, the size, and its state: `waiting to accept` / `Accept · Decline` / `sending|receiving N% · Cancel` /
  `interrupted · Resume` / `declined` / `cancelled` / `failed: <reason>` / done (`Save as…`, and for images the
  thumbnail). Hovering the name shows time and IP, as for messages.
- **Viewer:** clicking a thumbnail opens a PyChatter window showing the image scaled to fit, decrypted in
  memory only (never written to a temporary file), with **Save as…**. Images = what Pillow opens (PNG, JPEG,
  GIF first frame, WebP, BMP).
- **Sending (my call):** a 📎 **Attach…** button beside Send opens a file picker; the file goes to the current
  recipient ("To: …"). **Ctrl+V** in the message box with an image on the clipboard (e.g. a screenshot) asks
  "Send this screenshot to <name>?" with a small preview, then sends it as `screenshot-<time>.png`. Attach is
  disabled (with a tooltip) for a recipient without a password.
- **Settings > Files…** (my call): the automatic-download size limit (MB) and the daily automatic allowance
  per contact (default 10).

## Design

### Transfer (my calls)
- **Offer / accept / data, all Direct.** Chat already needs each side to reach the other's server, so:
  1. The sender sends a sealed **offer** (a normal PCE2 message carrying a JSON `kind: "file_offer"`: file id
     (random), name, size, SHA-256 of the content, MIME guess, and for images a small thumbnail made by the
     sender — JPEG, longest side 320 px, at most 64 KB).
  2. The receiver decides (automatic or Accept) and sends a sealed **accept** (`kind: "file_accept"`, file id,
     first missing piece) or **decline** back to the sender's server. Either side can send a sealed **cancel**
     for a file in progress (Cancel, or Delete file on an unfinished file).
  3. The sender opens a **file connection** to the receiver's server and streams the pieces; the receiver
     answers on the same socket with "have up to piece N" so the sender knows what arrived.
- **File connections** are recognised by their first bytes (a separate magic, e.g. `PCF1`), handled by a
  streaming handler (no read-everything-into-memory, no 10-second total timeout; an idle timeout instead).
  Plain message connections are unchanged.
- **Pieces:** 1 MiB, each sealed with AES-GCM under a key derived from the connection password (same KDF and
  salt scheme as messages); the AAD binds file id, piece index and piece count, so pieces can't be reordered,
  dropped silently or moved to another file. The receiver checks the SHA-256 at the end; a mismatch fails the
  transfer.
- **Resume:** if the connection drops, the sender retries a few times with back-off while the app runs; then
  the line shows `interrupted · Resume` on both sides. After a restart, Resume asks the receiver for the first
  missing piece and continues. The sender reads from the original file each time; if it changed (size or
  modified time) or is gone, the transfer fails with that reason.
- Messages keep working during transfers (separate connections, separate worker threads). Several files can
  be in flight; how many run at once is the builder's call.
- Replay protection: offers/accepts carry message ids like messages and go through the seen-id check.

### Storage (receiver)
- `files/` next to `chat_app.db`. Each received file gets a random file name (no name, size or contact in it)
  and a random 32-byte **file key**; each piece is stored sealed with that key (AAD: file id + piece index), so
  the file is written as it arrives and never exists in plaintext on disk.
- The file's message row (`messages2`, sealed as today) holds: file id, name, size, MIME, SHA-256, thumbnail,
  state, pieces received, the file key and the on-disk name. Destroying the row's key material makes the file
  unreadable even if fragments survive on an SSD; the file itself is then deleted.
- **Save as…** decrypts piece by piece to the chosen path (progress for big files, off the Tk thread).
- **The sender's side** keeps a row too (direction out): name, size, thumbnail, state and the original path
  (inside the sealed row), so its line can show progress and Resume. The sender does **not** copy the file into
  `files/` (my call: a multi-GB copy for every send isn't worth it); its done line shows the thumbnail and
  "sent".
- Auto-delete, Keep, Delete Logs, Erase and Forgot password? delete the matching `files/` entries with the
  rows (Erase and reset delete the whole folder). Auto-delete uses the row's time like any message.
- Log search matches file names.

### Accept rules
- Automatic when all of: the sender is a contact with a password; size ≤ the limit; the contact's automatic
  count for today < the allowance; free disk space ≥ size + a margin (builder's call, e.g. 1 GB). Otherwise the
  line waits for Accept / Decline.
- The per-contact count and its day are stored in the contact's sealed row.
- A pending offer waits indefinitely (until declined, auto-deleted or erased); the sender's line shows
  `waiting to accept`.

### Details settled after the builder check (my calls)
1. **Pasted screenshots** have no original file, so the sender stores them encrypted in its own `files/`
   (same per-file key scheme as received files). They survive a restart (Resume works), the sender's
   thumbnail opens the viewer, and they follow auto-delete, Keep, Delete Logs, Erase and reset like received
   files. Files picked with Attach… are still read from their original path (no copy).
2. **Wire marker:** file connections start with a visible `PCF1` marker for now. The next roadmap item
   (remove the visible `PCE2` marker and pad sizes) covers file connections in the same step (fixed-size sealed
   header, padded last piece) rather than this release trying to do it alone. With no older peers to support
   (user), the offer/accept/decline/cancel messages may use a new message-payload version freely.
3. **Offers that never get an answer** expire on the sender's side after 30 days (the same window as replay
   protection): the line shows `not accepted` and the sealed row drops the original path.

## Non-goals
- No relay (files go Direct now; Relay mode comes later and can carry files then).
- No video/audio previews, no folders, no multi-file zip, no sending one file to several contacts at once,
  no compression, no file transfer to contacts without a password.
- No change to how normal messages travel or are stored.

## Constraints
- Windows 11, Tkinter/ttkbootstrap, Pillow already a dependency; no new native libraries.
- Process rules for this machine (no focus-stealing test runs) apply to building it.
- Ships as **2.7.0**; README "Send files" section and "Changes in 2.7.0".

## Left to the builder
- Exact frame layouts, the `PCF1` handshake, idle timeout, retry counts and back-off.
- Concurrency limit, disk-space margin, MIME guessing.
- How the inline thumbnail and the clickable parts of a file line are drawn in the Text widget.
- Test strategy: real sockets on localhost for transfer/resume/cancel; a synthetic multi-GB-sized test is not
  required (piece logic tested with small pieces), but one test should cover a file larger than a few pieces.
