# Server and Add Connection in the Settings menu (v2.2.0) — design

Status: approved in conversation · 2026-12-08

## Intent

The bottom row ("Your Server" and "Their Connection" groups) is wasted space: a port field, a Server
button and an add-connection form that are used rarely but sit on screen all the time. Move both into the
Settings menu so the connection list and the log get the room. The server starts by itself.

## Decisions (user)

- Server and Add Connection become Settings menu items; the bottom row goes away.
- The server **starts automatically** (approach 1 below).

## Approaches

1. **Auto-start (picked).** Remember the port, start the server at unlock, Settings → Server… to change the
   port or stop it, a small status label in the header. Trade-off: the app opens a listening port without
   a click (Windows Firewall may ask the first time).
2. Manual, as today, but in a dialog. Rejected: still a click every session, now buried in a menu.
3. Menu checkmark only, no status on screen. Rejected: you can't tell whether you can receive.

## Design

- **Settings menu:** `Add Connection…`, `Server…`, separator, then the existing `Lock Settings…`, separator,
  Theme / Log Font Size / Connections Font Size.
- **Port saved:** the server port is a saved setting (default 6443), like theme and font sizes.
- **Auto-start:** the first unlock of each run starts the server on the saved port (after a reset with a
  forgotten password, the next unlock starts it again; the reset still stops it). Locking does not stop it,
  as today.
- **Start failure (port busy, no permission):** no pop-up at startup. The log gets a notice
  ("Could not start server on port 6443: …") and the header label shows the server is off.
- **Header status label** next to the encryption badge: `Server on :6443` in the green
  (`UI_COLORS["server_running"]`, made readable on the frame background), or `Server off` in the red
  (`UI_COLORS["server_stopped"]`). Clicking it opens Server….
- **Server… dialog:** Port field, Start / Stop button (one button, its text follows the state), a status line.
  Starting on a port saves that port. A bad or busy port shows the same error messages as today, in the
  dialog. Changing the port while running: Stop, then Start (my call — no separate Restart button).
- **Add Connection… dialog:** IP, Port, Nickname, Color (next free color suggested), Add button; Enter in a
  field adds. On success the dialog closes and the new connection is selected (as today); on an error
  (the existing messages) it stays open with the fields kept.
- Both dialogs are closed when the app locks (as other dialogs are), and only one of each opens at a time.
- **Help → How to Connect…** text: refer to Settings → Server… / Settings → Add Connection… instead of the
  two groups; it already shows the listen port.
- The window's minimum size may shrink in height now that the row is gone (builder's call).
- **Version** 2.2.0; README (Connections / server sections, "Changes in 2.2.0") and the screenshot updated.

## Non-goals

- No change to the network, wire, storage schema (the port uses the existing settings table), lock or
  encryption code.
- No keyboard shortcut for the new menu items.

## Left to the builder

- Whether ServerPanel / ConnectionForm become the dialogs' bodies or are replaced.
- Exact dialog layout and spacing, in the style of the existing Lock Settings dialog.
