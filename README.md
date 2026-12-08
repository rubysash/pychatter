# pychatter
Python Chat Client so everything not going through big data collection server.

![PyChatter chat window with a sample conversation](docs/images/chat-window.png)

*Sample conversation, made-up names and addresses. Each connection shows its nickname in its own color;
your own messages are bold and start with →. Hovering a name shows when the message was sent and from which IP.*

## etc

- Run the pychatter.py after installing the requirements.txt
- Tested only on windows 11 currently
- Needs ip exposed if routing it, of course.

## Layout

- `pychatter.py` - entry point (`main()`)
- `chatter/` - the app package: `app.py` (ChatApp), `storage.py` (SQLite), `network.py` (TCP transport),
  `messaging.py`, `sound.py`, `connections.py` (add/delete/rename/recolor connections), `theme.py`
  (themes, font sizes, saved preferences), the lock screen (`auth.py`, `lock_screen.py`, `lock_settings.py`),
  plus the UI pieces (`log_view.py`, `connection_list.py`, `connection_form.py`, `server_panel.py`,
  `menus.py`, `widgets.py`, ...)
- `tests/` - pytest suite
- `tools/` - standalone helper scripts (wav generator, DB dumper, ...), not used by the app
  (`db_manager.py` is experimental). Run them from the repo root, e.g. `python tools/make_wavs.py`;
  they need `requirements-dev.txt`.

## Lock screen

The window can be locked behind a password so people walking past can't read your chats.

- **First launch after upgrading:** you're asked to create a lock password (at least 8 characters,
  typed twice) before any chat content is shown. There's no skip.
- **When it locks:** at startup; when you click **Lock** (next to Freeze) or press **Ctrl+L**; and after
  5 minutes without keyboard or mouse activity in the window.
- **Settings > Lock Settings…**: change the password (current, new, confirm) and the idle time in
  minutes (0-120; 0 turns the idle lock off). Leave the password fields empty to change only the idle time.
- **Wrong password:** "Incorrect password." and the field is disabled for 1, 2, 4, 8, 16 seconds, then
  30 seconds for every failure after that. Nothing is ever locked out or wiped.
- **While locked:** your server keeps receiving and saving messages, sounds still play and the title may
  flash "New Message!", but no message text, IPs or connection names are shown. Messages that arrived
  while locked are in the log when you unlock (unless Freeze is on - they appear when you turn it off).

**What it does not protect.** This is a privacy screen, not encryption. It only hides the window: the
message history in `chat_app.db` stays readable by anyone who can open that file (another account
with access to the folder, an administrator, malware, a copied disk or backup). The password is stored
only as a salted scrypt hash, but anyone who can edit the database can remove the lock. Anyone using your Windows
account can remove the lock or open `chat_app.db`, so lock Windows (Win+L) when you step away. Encrypting the
history is a separate item on the Todo list.

A dialog or menu that is already open when the window locks (for example a Delete Logs or Delete Connection
confirmation, which names the IP) stays on screen until it is dismissed; confirming a delete after the
lock has come up does nothing.

**Forgot the password?** Close the app, open a Command Prompt in the pychatter folder and run (or `python` if you don't use a .venv):

```
.venv\Scripts\python -c "import sqlite3; c=sqlite3.connect('chat_app.db'); c.execute(\"DELETE FROM settings WHERE key='lock_password_hash'\"); c.commit()"
```

The next launch asks you to create a new password. Your messages and connections are kept.

## Connections

- **Add** one under "Their Connection": IP, Port, an optional **Nickname**, a color, then **Add Connection**
  (or Enter in any of the fields). Adding an existing IP:port again updates its color, and its nickname
  if you typed one.
- The Connections list, the "Logs for:" heading and the log show the nickname instead of the IP (no
  nickname: the list shows `ip:port`, the log the IP). Hover a name in the log for the timestamp and IP.
- **Search** box above the list: start typing (e.g. `77`) and after a second only the connections whose
  name contains it are left (`77something`, `1977Mustang`). Case doesn't matter; Escape clears it.
- **Right-click** a connection for **Rename…**, **Color** and **Delete Connection…** (its messages are kept).
- **Who you send to** is shown as "To: name" under the message box: the connection you clicked in the
  list, or the sender of a message you clicked in the log. Showing all messages keeps the last one.

## Settings menu

- **Lock Settings…** (see Lock screen).
- **Theme**: four dark (Darkly, the default, Superhero, Cyborg, Solar) and four light themes (Flatly,
  Litera, Cosmo, Yeti). Connection colors are darkened on light themes so they stay readable (WCAG AA).
- **Log Font Size** and **Connections Font Size** (8-20).

Your choices are saved in `chat_app.db` as soon as you pick them.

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

1. Start your server ("Your Server" > Port, then **Server**; it reads **Server On** while running).
2. Tell the other person your IP and your listen port, e.g. `192.168.1.20:6443`
   (the dialog shows yours and has **Copy My IP:Port**).
3. Add *their* connection: their IP plus the server port **they** set on their machine -
   not yours - and a nickname if you like.
4. Click them in the Connections list and send. If nothing arrives, each of you allows your
   own server port through the firewall (below).

## Windows Firewall

In the app, **Help > Windows Firewall Setup…** builds these commands for you: type the
other computer's IP (your listen port is filled in) and use **Copy Allow Command** /
**Copy Remove Command**, then paste into an elevated Command Prompt or PowerShell.

Your server listens on TCP port 6443 by default ("Your Server" > Port). To let a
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

## Todo

- encryption
- send files

  
