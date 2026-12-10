# pychatter
Python Chat Client so everything not going through big data collection server.

![PyChatter chat window with a sample conversation](docs/images/chat-window.png)

*Sample conversation, made-up names, addresses and files. Each connection shows its nickname in its own
color, after a green lock (encrypted) or a biohazard sign; your own messages are bold and start with →. One
connection has no password yet, so its row flashes red and the badge next to Lock reads "Some chats NOT
encrypted". "Server on :6443" shows your server is listening. The ★ marks a message kept from auto-delete.
File lines: a picture you sent, with its thumbnail; a received PDF ready to **Save as…**; and a 3.4 GB file
waiting for **Accept** or **Decline** (too big to download by itself). Hovering a name in the log shows
when the message was sent and from which IP.*

## Working now

- Chat between two copies of PyChatter, each sending straight to the other (Direct): works as-is on a
  local network; across the internet the receiving side needs a port forward (see Connecting to someone).
- End-to-end encryption with a password per connection; messages are stored encrypted, and the lock
  screen (password, idle lock, Ctrl+L) protects the window.
- Privacy at rest: contacts' addresses and every message's time and direction are encrypted on disk too,
  so a copy of `chat_app.db` doesn't say who you talk to or when. Per-contact auto-delete of old messages,
  **Keep** for messages you want to hold on to, **Delete message…** for one message or a highlighted range
  (kept ones are skipped), and **Settings > Erase everything…**.
- **Send files** to a contact with a password: 📎 **Attach…** or Ctrl+V for a screenshot. Received files
  get **Save as…**, and images also show a thumbnail in the log; received files are stored encrypted (see
  Send files).
- A lock or biohazard icon on every connection, plus the badge next to Lock.
- The server starts by itself when you unlock (saved port, default 6443); **Settings > Server…** and
  **Settings > Add Connection…** replace the old bottom row.
- A draggable divider between the Connections list and the chat; the width is remembered.
- A contact's address can be an IPv4 address, an IPv6 address or a hostname (e.g. a dynamic-DNS name that
  follows a changing home IP). The server listens on IPv4 and IPv6, and messages are filed under the
  contact even when a hostname's IP changes.
- Search the chat log: the box above the log searches the current view's whole history for a word and
  shows the newest 500 matches, highlighted.
- Themes, font sizes, connection search, rename, colors, and the Help dialogs (How to Connect, Windows
  Firewall).
- Checked by the automated test suite and on Windows 11.

## What's next

1. Remove the visible `PCE2` marker from messages (and `PCF1` from file connections) and pad message sizes,
   so length and format reveal less.
2. **Relay mode** (last): per connection, choose Direct or Relay. A Relay connection goes through a small
   Cloudflare relay you host, so neither side needs a port forward, messages arrive in real time and wait
   while the other person is offline. Encrypted end to end; the relay only sees scrambled data. Comes
   with a diagram and setup instructions. Files can then also go through the relay.
3. Small fix: the header can lose a few pixels at 200% display scaling and the minimum window width.

## etc

- Run the pychatter.py after installing the requirements.txt
- Tested only on windows 11 currently
- Needs ip exposed if routing it, of course.

## Layout

- `pychatter.py` - entry point (`main()`)
- `chatter/` - the app package: `app.py` (ChatApp), `storage.py` (SQLite), `network.py` (TCP transport),
  `messaging.py`, `sound.py`, `connections.py` (add/delete/rename/recolor connections), `theme.py`
  (themes, font sizes, saved preferences), the lock screen (`auth.py`, `lock_screen.py`, `lock_settings.py`),
  encryption (`crypto.py` AES-GCM and scrypt, `vault.py` the key that protects `chat_app.db`, `wire.py` the
  encrypted message format, `keyring.py` connection passwords for the network threads),
  files (`files.py` file lines, offers and the accept rules, `transfer.py` file connections, `file_store.py`
  the encrypted stored files, `thumbs.py` thumbnails), plus the UI pieces (`log_view.py`, `file_line.py`,
  `file_viewer.py`, `file_dialogs.py`, `connection_list.py`, `server_control.py`,
  `server_dialog.py`, `add_connection_dialog.py`, `password_dialog.py`, `encryption_badge.py`, `menus.py`,
  `widgets.py`, ...)
- `tests/` - pytest suite
- `tools/` - standalone helper scripts (wav generator, DB dumper, ...), not used by the app. Run them
  from the repo root, e.g. `python tools/make_wavs.py`; they need `requirements-dev.txt`.

## Lock screen

The window can be locked behind a password so people walking past can't read your chats.

- **First launch:** you're asked to create a lock password (typed twice) before any chat content is
  shown. There's no skip. The password needs at least 12 characters with an uppercase letter, a lowercase
  letter, a number and a symbol, and only printable ASCII characters (no accents or emoji).
- **When it locks:** at startup; when you click **Lock** (next to Freeze) or press **Ctrl+L**; and after
  5 minutes without keyboard or mouse activity in the window.
- **Settings > Lock Settings…**: change the password (current, new, confirm) and the idle time in
  minutes (0-120; 0 turns the idle lock off). Leave the password fields empty to change only the idle time.
  Changing the password keeps your history readable.
- **Wrong password:** "Incorrect password." and the field is disabled for 1, 2, 4, 8, 16 seconds, then
  30 seconds for every failure after that. Nothing is ever locked out or wiped.
- **While locked:** your server keeps receiving and saving messages, sounds still play and the title may
  flash "New Message!", but no message text, IPs or connection names are shown. Messages that arrived
  while locked are in the log when you unlock (unless Freeze is on - they appear when you turn it off).

**What it encrypts.** The lock password protects `chat_app.db`: contacts (addresses, ports, colors,
nicknames, connection passwords) and messages (text, time, direction, the sender's IP and port) are
encrypted in the file (AES-256-GCM, with a random key that your lock password unlocks); see Privacy for
what still shows. **What it doesn't.** On the network, who talks to whom and when stays visible. The keys
stay in memory while the app runs, including while the lock screen is up, so the lock screen is still only
a privacy screen against someone at your keyboard, and malware or anyone using your unlocked Windows
account can read your chats. Lock Windows (Win+L) when you step away.
**On the network**, an encrypted chat hides the message text, but message lengths and timing are visible,
and someone who records the traffic can try to guess the connection password offline, as many times as
they like (scrypt and the 12+ character rules slow this down; a long, random password is what really
stops it). There is no forward secrecy: if a connection password ever leaks, every recorded message sent
under it can be read, including old ones.

A dialog or menu that is already open when the window locks (for example a Delete Logs or Delete Connection
confirmation, which names the IP) stays on screen until it is dismissed; confirming a delete after the
lock has come up does nothing.

**Forgot the password?** Click **Forgot password?** on the lock screen. Resetting **permanently deletes
all contacts, chat history, nicknames and connection passwords** (contacts too, since 2.6.0: their
addresses are encrypted under the forgotten password). Your settings stay. You have to type `RESET` to
confirm, then you create a new lock password. There is no way to get the old history back. Anyone at your
locked PC can do this: it destroys the history without revealing it.

## Connections

- **Add** one with **Settings > Add Connection…**: Address (an IPv4 or IPv6 address, or a hostname), Port,
  an optional **Nickname**, a color, then **Add** (or Enter in any of the fields). It is unavailable while
  the app is locked. Adding an existing address:port again updates its color, and its nickname if you
  typed one. A hostname and the IP it points to count as different connections.
- **Hostnames** are looked up only when needed: when you send; when an encrypted message arrives from an IP
  that no connection matches, or from a matched IP but opens with none of the matched passwords (to see
  whether it is a hostname contact whose IP changed); and after **Set Password** (to open messages that
  arrived before). Plain text or junk from an unknown IP (e.g. a port scanner) never causes a lookup.
  Answers are kept for 10 minutes. Adding a connection looks nothing up, so a name that doesn't resolve yet
  is accepted.
- **IPv6** senders are matched to a contact by their /64 network prefix, not the exact address: Windows
  sends from temporary privacy addresses that change. The password still proves who sent an encrypted
  message. IPv6 has not yet been tested on a real network.
- Connections saved by 2.3.1 or older whose address or port today's Add Connection would refuse (e.g.
  `MyPC`, `my host`, port 70000) are kept as they are and still work: send, delete, rename, Set Password
  and color. A name like `MyPC` is looked up as `mypc`; an address that isn't a valid name is never looked
  up.
- The Connections list, the "Logs for:" heading and the log show the nickname instead of the address (no
  nickname: the list shows `host:port` or `[ipv6]:port`, the log the address). Hover a name in the log for
  the timestamp and the IP the message came from.
- **Search** box above the list (the magnifying glass): start typing (e.g. `77`) and after a second only
  the connections whose name contains it are left (`77something`, `1977Mustang`). Case doesn't matter;
  Escape clears it.
- **Search the log** with the box above the chat log, on the same line as the list's search box: after a
  second the log shows only the messages whose text contains what you typed, over the current view's whole
  history (all messages, or the connection picked in the list), newest 500 matches, with every occurrence
  highlighted. The heading says how many there are (`Logs for: All Messages · 2 matches`). Case doesn't
  matter; names, times and IPs aren't searched. Picking another connection searches its log instead; new
  messages that match appear as they arrive. Escape, or an empty box, shows the normal log again.
- The first row, **All Logs Combined**, shows every connection's messages together.
- **Width:** drag the divider between the Connections list and the chat to make the list wider or
  narrower. The width is remembered; until you move it, the list starts wide enough for its font size. The
  list is never narrower than 150 pixels, and the divider stops before the chat header (Delete Logs, Freeze,
  Lock, the badge and the server state) would be cut off. When the window gets too narrow for both, the list
  gives way.
- **Right-click** a connection for **Rename…**, **Set Password…**, **Auto-delete…** (see Privacy),
  **Color** and **Delete Connection…** (its messages are kept).
- **Right-click** a message in the log for **Keep (never auto-delete)** (kept messages show a ★ before the
  name) and **Delete message…**. Highlight several lines first to delete them together (see Privacy).
- **Passwords:** a connection with a password sends and receives encrypted messages. Agree on the password
  with the other person out of band (in person or by phone, not over this chat), then both of you right-click
  the other and choose **Set Password…** (same rules as the lock password). Leave both fields empty and
  save to remove it; the chat is then no longer encrypted.
- **Icons:** every connection shows an icon before its name: a green lock when it has a password
  (encrypted), otherwise a biohazard sign. A saved password that can't be read also shows the biohazard.
- **Not encrypted:** a connection without a password flashes red in the list (its biohazard and name,
  muted between flashes), and the badge next to **Lock** reads "Some chats NOT encrypted" (red,
  flashing) instead of "All chats encrypted" (green).
- **If it can't be read:** a message that can't be decrypted shows `name: [invalid decryption, right-click
  the user]`: the passwords differ, or you haven't set a password for them yet, so set the right one and the
  message opens by itself. From an IP that isn't in your Connections list it shows `ip: [invalid decryption,
  add this IP as a connection]`: add the connection, then set its password. A plain message from someone you
  have a password for shows `(not encrypted)` after it.
- **Changing a password** never makes your history unreadable: the history is encrypted under your lock
  password, not the connection password. The previous password still opens incoming messages until the other
  person switches too. A message that arrives sealed with an older password than that stays invalid until you
  enter that password again.
- **Who you send to** is shown as "To: name" under the message box: the connection you clicked in the
  list, or the sender of a message you clicked in the log. Showing all messages keeps the last one.

## Send files

Photos, screenshots and other files go straight to the other person's server, encrypted end to end like
messages. Each file is a line in the log at the moment it was sent. Files only go between contacts with a
connection password (both sides need 2.7.0); senders who aren't your contacts are refused.

- **Send** with **📎 Attach…** next to Send: pick a file and it goes to the connection shown as "To: …"
  under the message box. Attach… is greyed out until that connection has a password (hover it to see why).
  The file is read from where it is, never copied, so leave it alone until it's sent: if it changes or
  disappears, the transfer fails with `the file changed` or `the file is gone`. Files can be up to 32 GB.
- **Screenshots:** with an image on the clipboard (e.g. after Win+Shift+S), press **Ctrl+V** in the message
  box. PyChatter asks "Send this screenshot to <name>?" with a small preview (Enter sends, Escape cancels)
  and sends it as `screenshot-<date>-<time>.png`. Text on the clipboard pastes as usual. A screenshot has no
  file of its own, so your copy is kept encrypted in `files/`, like a received file.
- **The line** reads like a message line (→ for yours, the name in the contact's color, ★ when kept),
  then 📎, the file name, the size and where it is: `preparing…` (your side checks the file first),
  `waiting for <name> to accept · Cancel`, `Accept · Decline`, `sending N% · Cancel` or `receiving N% ·
  Cancel`, `interrupted · Resume`, `sent`, `Save as…`, `declined`, `cancelled`, `failed: <reason>`,
  `not accepted` or `deleted`. Images show a thumbnail under the line.
- **Accept rules:** a file downloads by itself when it is at most **200 MB**, fewer than **10** files from
  that contact have downloaded by themselves today, and at least 1 GB of disk space would be left. Anything
  else waits for **Accept** or **Decline** on its line. Change both numbers in **Settings > Files…** (0 MB:
  every file waits). Files you accept by hand don't count towards the 10.
- **Interrupted:** if the connection drops, the sender tries again a few times; then both lines show
  `interrupted · Resume`. **Resume** on either side carries on from the first missing piece, also after a
  restart.
- **Save as…** on a received file decrypts it to where you choose (the line shows `saving N%` for big
  files); the log says `Saved <name>` when it's done.
- **Viewer:** click a thumbnail to open the image scaled to fit the screen, decrypted in memory only (never
  written to a temporary file), with **Save as…**. Escape closes it.
- **Delete file:** right-click a file line and choose **Delete file**. The stored file is deleted and the
  line stays, reading `deleted`. A file still waiting or transferring is declined or cancelled first. A kept
  (★) file asks before it goes.
- **Keep (never auto-delete)** and **Delete message…** work on file lines as on messages. Delete message…
  removes the whole line and the stored file; a transfer still running stops without telling the other side.
- **Where they're kept:** received files and your screenshots are stored encrypted in a `files` folder next
  to `chat_app.db`, each under its own random key, which is kept inside the file's encrypted line in
  `chat_app.db`. They never exist unencrypted on your disk unless you **Save as…**. Auto-delete, Delete
  message…, Delete Logs, Erase everything and Forgot password? delete them with their lines.
- **What the other side is told:** only your own **Decline**, **Cancel** or **Delete file** on a file that
  is still waiting or transferring. Auto-delete, Delete message…, Delete Logs, Erase everything and Forgot
  password? send nothing; an offer nobody answers shows `not accepted` on the sender's side after 30 days.
- **Direct only** for now, like messages: the other person's server must be reachable (see Connecting to
  someone). Relay mode (planned) will carry files too.

## Settings menu

- **Add Connection…** (see Connections) and **Server…** (port, start/stop; the port is saved when you
  start the server on it). Locking leaves the server running; a **Forgot password?** reset stops it until
  the next unlock.

  ![Server dialog](docs/images/server-dialog.png)
  ![Add Connection dialog](docs/images/add-connection-dialog.png)
- **Lock Settings…** (see Lock screen).
- **Auto-delete…** and **Erase everything…** (see Privacy), and **Files…**, the automatic-download limits
  (see Send files). They do nothing while the app is locked.
- **Theme**: four dark (Darkly, the default, Superhero, Cyborg, Solar) and four light themes (Flatly,
  Litera, Cosmo, Yeti). Connection colors are darkened on light themes so they stay readable (WCAG AA).
- **Log Font Size** and **Connections Font Size** (8-20).

Your choices are saved in `chat_app.db` as soon as you pick them.

## Privacy

**What's encrypted on disk.** Everything about who and when: contacts' addresses, ports, colors,
nicknames, connection passwords and auto-delete settings; every message's text, time, direction, contact,
and the IP and port it came from; and the recent message ids PyChatter keeps to spot repeated messages,
with the times they were seen. All of it is encrypted with the key your lock password protects. **What
still shows** to someone who copies `chat_app.db` without the password: how many contacts and messages
there are, their rough sizes, and which messages belong to the same (unnamed) contact. A file's line is a
larger row than a message's (it carries the file's details and thumbnail), and `files/` holds one opaque file
with a random name per stored file; their sizes and timestamps show roughly how big the files are and when
they were stored. Your settings are not
encrypted: theme, font sizes, server port, divider width, the idle-lock minutes, the Unknown senders
auto-delete days, the Files… limits and the name of the v1 backup file (if there is one).

**Auto-delete.** Right-click a contact and choose **Auto-delete…** to delete its messages once they are
older than a number of days (1-3650; 0 means never, the default). **Settings > Auto-delete…** lists every
contact with its value, an **Unknown senders** line for messages no contact owns, and **Set all to** to
fill every line at once. Auto-delete runs when you first unlock, right after you save a change, and every
hour while the app runs (also behind the lock screen); the log says how many messages it removed. A
message's age is counted from its time, and it follows the rule of the contact the log names it after.

![Settings > Auto-delete dialog](docs/images/auto-delete-dialog.png)

**Keep.** Right-click a message in the log and choose **Keep (never auto-delete)**; it shows a ★ before
the name and auto-delete leaves it alone. Delete Logs and Erase everything still remove kept messages, and
Delete Logs' question says how many kept messages it will delete.

**Delete messages.** Right-click a message and choose **Delete message…** to remove just that one from your
log, or highlight a range of lines (drag across them, or click in the log and press Ctrl+A for everything
shown), right-click inside the highlight and choose **Delete N messages…**. Every line the highlight touches
counts, even partly. Kept messages are never deleted this way: the count leaves them out, the question says
how many are skipped (`Delete 2 messages? Only your copy is deleted. 1 kept message is skipped.`), and the
item is greyed out when everything highlighted is kept. Only your copy goes; the other person keeps theirs.
A received file's stored copy goes with its line. Nothing happens while the app is locked. A new message
redraws the log and clears the highlight, so highlight again if one arrives.

![Right-click menu over three highlighted lines, one of them kept: Delete 2 messages…](docs/images/delete-messages.png)

**Erase everything.** **Settings > Erase everything…** (only while unlocked) wipes your contacts, all chat
history, saved connection passwords, the recent message ids, your settings (all but the idle-lock minutes)
and the old unencrypted v1 backup (`chat_app-v1-unencrypted*.db`) if there is one, then scrubs the file.
Type your lock password and click the red **Erase**; a wrong password changes nothing. The old encryption
key is destroyed: your lock password stays and protects a new, empty key, so anyone who later gets the
password finds an empty app. Tick **Also change my lock password** to set a new one in the same step. On an
SSD, fragments of old data can survive inside the drive, but they can't be read without the destroyed key.
A fragment of that key could survive the same way, locked by your current password; changing the password
in the same step means the password you use from then on can't open it. The server restarts on the
default port, 6443, and the log says "Everything was erased." The theme, font sizes and divider keep their
look until you restart PyChatter, which then starts with the defaults.

![Settings > Erase everything dialog](docs/images/erase-dialog.png)

**Deleting scrubs.** Delete message…, Delete Logs, Delete Connection, auto-delete, Forgot password? and
Erase everything overwrite what they remove inside `chat_app.db`, so deleted rows don't linger in the file's free space.

**Hostname lookups.** When PyChatter looks up a contact's hostname it uses Windows' normal DNS, so whoever
runs your DNS (usually your ISP or router) can see the names you look up. To encrypt those lookups, turn on
encrypted DNS in Windows 11: **Settings > Network & internet**, open your Wi-Fi or Ethernet connection,
**DNS server assignment > Edit**, choose **Manual**, turn on IPv4, enter a Preferred DNS such as `1.1.1.1`
(Cloudflare) or `9.9.9.9` (Quad9), and set DNS over HTTPS to on, with the option for encrypted only. The
exact wording varies between Windows builds; in short, set DNS to 1.1.1.1 or 9.9.9.9 and choose encrypted
only. This protects every program on the PC, not just PyChatter.

**Pick hostnames that don't say what they're for.** A dynamic-DNS name like `carl-chat.example.net` tells
anyone who sees the lookup what it is. Use something neutral.

**What someone watching sees in Direct mode.** The message content is encrypted (when the connection has a
password). But anyone watching the network (your ISP, the owner of the network you're on) can see that your
IP is talking to theirs, when, and roughly how much. A file goes over a connection of its own that starts
with a visible `PCF1` marker, and its size shows roughly the file's size. Encrypted DNS hides the name you
looked up, not who you then connect to. Relay mode (planned) will hide who you talk to from your own network.

## Changes in 2.8.1

- README: new screenshots of the window (with file lines) and of the Delete messages menu, and Delete
  message… is now mentioned wherever the README lists what deletes messages and files.

## Changes in 2.8.0

- Right-click a message and choose **Delete message…** to remove it from your log. Highlight several lines
  first (drag, or Ctrl+A) and right-click inside the highlight to delete them all at once.
- Messages marked Keep are skipped, and the question says how many.
- Only your copy is deleted; the other person keeps theirs. A received file goes with its line.

## Changes in 2.7.1

- After a failed "Forgot password?" reset, the file lines keep working: they are loaded again at the next
  unlock, so clicks and updates work and a sender's retry is accepted.
- Errors with no message of their own now read properly (for example "unexpected error (ValueError)")
  instead of "()".
- Quitting, Erase or a reset while a resumed download is being checked no longer pauses.
- Save as… on a file you're still sending asks you to wait until it's sent, instead of mixing up the two
  progress counters.

## Changes in 2.7.0

- **Send files** to a contact with a password (see Send files): **📎 Attach…** next to Send, or **Ctrl+V**
  in the message box to send a screenshot from the clipboard after a preview.
- **File lines in the log** with the name, size and state; thumbnails for images, which open in a viewer;
  **Accept · Decline**, progress with **Cancel**, **Resume** after a dropped connection or a restart, and
  **Save as…**. Right-click a file line for **Delete file** (the line stays) and **Keep (never
  auto-delete)**.
- Files up to 200 MB download by themselves, at most 10 per contact per day; bigger ones wait for Accept.
  Change both in the new **Settings > Files…**.
- Received files and your screenshots are stored encrypted in `files/` next to `chat_app.db`, and
  auto-delete, Delete Logs, Erase everything and Forgot password? delete them with their lines, telling the
  other side nothing.
- Files go Direct only, and both sides need 2.7.0.

## Changes in 2.6.1

- **Auto-delete re-runs after a save made mid-run:** a rule saved while a run is going now gets one more
  run right after it, instead of waiting up to an hour for the rows that run had already passed.
- **Settings > Auto-delete… scrolls:** with more than 10 contacts the rows scroll (mouse wheel too) and
  Save, Set all and Unknown senders stay in view; contacts with the same name show their address too.
- **Lock Settings… and the Help dialogs** no longer open from the lock screen.
- **Removed `tools/db_manager.py`:** an old experimental helper (unauthenticated AES-CBC, its own tables)
  that never matched the app's database format.

## Changes in 2.6.0

- **Privacy at rest.** Contacts' addresses, ports and colors, every message's time, direction, contact and
  sender IP and port, and the recent message ids (used to spot repeated messages) are now encrypted in
  `chat_app.db`, like message text and nicknames already were. What still shows without the password: how
  many rows there are, their rough sizes and which messages share an unnamed contact (see Privacy).
- **Upgrading:** the first unlock after upgrading converts your history once. The lock screen shows
  "Securing your history…" while it runs, then the log says "Your history is now encrypted on disk." The
  old readable tables are dropped and the file is scrubbed. If the conversion fails (e.g. a full disk),
  nothing changes, the app stays locked with "Couldn't secure your history: … Free some disk space and
  unlock again.", and the next unlock tries again.
- **Auto-delete** per contact (right-click a contact, or **Settings > Auto-delete…** for every contact,
  Unknown senders and Set all to), and **Keep (never auto-delete)** on single messages (right-click a
  message; kept ones show a ★). Delete Logs' question says how many kept messages it will delete.
- **Settings > Erase everything…** (only while unlocked, after your lock password): wipes contacts,
  history, saved passwords, settings and the old v1 backup, and destroys the old encryption key; the lock
  password stays, optionally changed in the same step.
- **Forgot password?** now removes your contacts too (their addresses are encrypted under the forgotten
  password); your settings still stay.
- **Delete Logs** and **Delete Connection** now scrub what they delete from the file, like auto-delete,
  reset and Erase do.

## Changes in 2.5.0

- **Search the chat log.** A search box above the log, level with the Connections search box, finds the
  messages that contain a word across the current view's whole history (newest 500 matches), highlights
  every occurrence and shows the number of matches in the "Logs for:" heading. It works like the
  Connections search: it filters after a one-second pause and Escape clears it. Message text is encrypted
  on disk, so the search decrypts the view's history in memory; nothing is indexed or written to disk.
- Both search boxes show a magnifying glass instead of the word "Search:", and hovering one says what it
  searches.
- A **Forgot password?** reset also empties the log search box.

## Changes in 2.4.0

- **Hostnames and IPv6.** A connection's address can be an IPv4 address, an IPv6 address (written
  `[addr]:port`) or a hostname. Hostnames are looked up only when needed (when you send, when an encrypted
  message can't be matched or opened, and after Set Password), and answers are kept for 10 minutes. Add
  Connection's first field is now **Address:**.
- IPv6 senders are matched by their /64 prefix (Windows' temporary privacy addresses change); IPv6 has not
  yet been tested on a real network.
- Connections saved by older versions with an address or port Add Connection now refuses stay usable as
  they are (send stays encrypted; delete, rename, Set Password and color work).
- The server listens on IPv4 and IPv6 (it falls back to IPv4 only if IPv6 can't be set up).
- Messages are filed under the contact (by address), so a hostname contact's history stays together when its
  IP changes. Existing databases are upgraded on startup.
- How to Connect says "IP or hostname" and lists your global IPv6 addresses; Windows Firewall Setup notes
  that rules need an IP.
- README: new Privacy section.

## Changes in 2.3.1

- README: "Working now" and "What's next" sections; new screenshots of the window and of the Server and
  Add Connection dialogs.

## Changes in 2.3.0

- A draggable divider between the Connections list and the chat sets how wide the list is; the width is
  remembered. When the window gets too narrow for both, the list gives way so the header stays whole.

## Changes in 2.2.0

- The bottom "Your Server" / "Their Connection" row is gone, so the log and the Connections list get more
  room.
- Your server now starts by itself when you unlock, on the saved port (default 6443). If that port is busy,
  the log says so instead of showing a pop-up.
- **Settings > Server…** changes the port and starts or stops the server; **Settings > Add Connection…**
  adds a connection. Both are at the top of the Settings menu and are unavailable while the app is locked.
- The header shows the server state next to the encryption badge: `Server on :6443` (green) or
  `Server off` (red). Click it to open **Settings > Server…**.
- The window is at least 940 pixels wide so the whole header fits; a long nickname in "Logs for:" is cut
  off instead of the buttons, the badge or the server state.

## Changes in 2.1.0

- **Per-connection icons.** Each connection in the list now shows a green lock (encrypted) or a biohazard
  sign (not encrypted) before its name; the biohazard flashes red with the name. The badge next to **Lock**
  is unchanged.
- The Connections list was rebuilt to show the icons; search, selection, the right-click menu and colors
  work as before.

## Changes in 2.0.0

- **Encryption.** The lock password now encrypts the history in `chat_app.db` (message text, nicknames,
  connection passwords), and each connection can have its own password that encrypts the messages between
  the two of you (see Lock screen and Connections).
- **Breaking:** the wire format changed, so 1.x and 2.0 can't exchange messages, and 2.0 starts with a new,
  encrypted database. An existing v1 `chat_app.db` is renamed to `chat_app-v1-unencrypted.db` (or
  `chat_app-v1-unencrypted-2.db`, `-3`, ... if that name is taken) and is never deleted; delete it yourself
  if you don't need it. It is not imported.
- New: **All Logs Combined** row, **Set Password…**, red flashing rows and the encryption badge, a
  **Forgot password?** reset on the lock screen, and a lock password with rules (12+ characters).
- Fixed: a crash when switching to the Litera or Yeti theme.

## Changes in 1.5.0

- Connection nicknames (new `nickname` column; older databases are upgraded on startup), a search box
  over the Connections list, and a right-click menu with Rename / Color / Delete.
- The "Send To" dropdown and Delete Connection button are gone: you send to the selected connection
  (shown as "To: ..." under the message box) and delete from the right-click menu.
- Log lines show the nickname without the timestamp; hover the name to see it.
- New Settings menu: Lock Settings (moved from the button), themes, log and connections font sizes.
- "Your Server" and "Their Connection" are one row each: Port + **Server**, and IP / Port / Nickname /
  Color + **Add Connection**.

## Changes in 1.3.0

- Lock screen (see above): password on startup, Lock button, Ctrl+L, idle lock, Lock Settings.
- When the window closes, messages still waiting to be sent after the 5-second wait are saved as
  failed instead of being lost.

## Changes in 1.2.0

- The code now lives in the `chatter/` package (one module per concern); `pychatter.py` is just the entry point.
- `config.py` moved to `chatter/config.py`. If you edited the old root `config.py`, re-apply those edits there.
- Helper scripts moved to `tools/`; a pytest suite and ruff config were added.
- Fixes: old v1.1.0 databases are migrated atomically (outgoing messages keep their direction);
  messages are sent and logged in the order you send them; unchecking Freeze refreshes the log at once;
  queued and in-flight messages are saved when the window closes.

## Run tests

```
pip install -r requirements-dev.txt
python -m pytest -q
```

## Lint

```
python -m ruff check .
```

## Connecting to someone

In the app, **Help > How to Connect…** walks through it. In short:

1. Your server starts by itself when you unlock, on your saved port (default 6443); the header shows
   `Server on :6443`. To use another port or stop it, click that label or choose **Settings > Server…**.
2. Tell the other person your IP (or a hostname that points to you) and your listen port, e.g.
   `192.168.1.20:6443`; an IPv6 address is written in brackets, `[2600::1]:6443`. The dialog shows your
   IPv4 and global IPv6 addresses (which may change) and has **Copy My IP:Port**.
3. Add *their* connection with **Settings > Add Connection…**: their IP or hostname plus the server port
   **they** set on their machine - not yours - and a nickname if you like.
4. Agree on a password (in person or by phone, not over the chat), then right-click them and choose
   **Set Password…**. Until you both have it, their row flashes red.
5. Click them in the Connections list and send. If nothing arrives, each of you allows your
   own server port through the firewall (below). Direct connection only needs a port forward on the
   router when the other person connects across the public internet; on a local network it works as-is.

## Windows Firewall

In the app, **Help > Windows Firewall Setup…** builds these commands for you: type the
other computer's IP (your listen port is filled in) and use **Copy Allow Command** /
**Copy Remove Command**, then paste into an elevated Command Prompt or PowerShell.

Your server listens on TCP port 6443 by default (**Settings > Server…**). To let a
specific machine reach it, add an inbound allow rule from an **elevated** (Run as
administrator) Command Prompt or PowerShell. This example only allows `192.168.1.100`:

```
netsh advfirewall firewall add rule name="PyChatter 6443 from 192.168.1.100" dir=in action=allow protocol=TCP localport=6443 remoteip=192.168.1.100
```

- `remoteip` also accepts a comma-separated list or a subnet, e.g. `remoteip=192.168.1.0/24`.
- If you change the listen port in the app, change `localport` to match.

Check or remove the rule later:

```
netsh advfirewall firewall show rule name="PyChatter 6443 from 192.168.1.100"
netsh advfirewall firewall delete rule name="PyChatter 6443 from 192.168.1.100"
```
