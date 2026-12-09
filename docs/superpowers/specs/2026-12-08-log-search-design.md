# Search the chat log (v2.5.0) — design

Status: approved in conversation · 2026-12-08

## Intent

The Connections list has a search box; the chat log should have one too, so you can find the messages that
contain a word. Both boxes show a magnifying-glass icon instead of the word "Search:".

## Decisions (user)

- A search box above the chat log, **on the same row as the Connections search box**, in the chat column.
- Typing filters the log to the messages containing the text.
- Replace the "Search:" label with a magnifying-glass icon (both boxes).
- Built before the at-rest encryption work (v2.6.0).

## Approaches

1. **Search the decrypted text in memory, whole history of the current view (picked).** Message text is
   encrypted on disk, so SQL `LIKE` can't search it; the app decrypts the current view's messages and filters.
   Fine for a personal chat history; the at-rest work later doesn't change this.
2. A plain-text search index on disk. Rejected: it would store message words unencrypted.
3. Search only the messages already loaded (newest 100). Rejected: it misses older messages, which is
   usually what you're searching for.

## Design

- **Layout:** the chat column gets a search row directly under its header row, at the same height as the
  Connections search row, so the two boxes line up across the divider. The Connections pane's search row stays
  where it is; the list and the log still start on the same line below.
- **Icon:** a magnifying glass drawn like the lock / biohazard icons (`chatter/icons.py`, Pillow, transparent,
  scaled to the font, theme text colour), before each search box; the word "Search:" is removed from the
  Connections box. Hovering the icon may show "Search" as a tooltip (builder's call).
- **What it searches:** the current view — all messages, or the contact selected in "Logs for:" — over its
  **whole history**, matching the message text, case ignored. It shows the newest **500** matches (oldest
  first, like the log); the heading reads `Logs for: <view> · N matches` (N = all matches, even past 500).
- **Behaviour like the Connections search:** filters after a 1-second typing pause (`SEARCH_DELAY_MS`),
  Escape clears it, an empty box shows the normal log.
- **Highlight:** every occurrence of the search text in the shown messages is highlighted (theme selection
  colour or similar, readable in light and dark themes).
- **Live:** while a search is active, new matching messages appear and non-matching ones stay hidden; the
  search must not re-decrypt the whole history every 1-second poll — re-run only when the view, the search
  text or the messages change.
- **Other actions while searching:** Delete Logs still deletes the whole contact's log (not just matches) —
  its confirmation is unchanged; clicking a name still selects the recipient; switching the view keeps the
  search text and searches the new view; a forgotten-password reset clears the log search box, as it already
  clears the Connections search (locking alone doesn't — the lock screen covers it).
- **Tab order:** Delete Logs, Freeze, Lock, Connections search, the list, the log search, the message box.
- **Version** 2.5.0; README (Connections / layout description, "Changes in 2.5.0", "What's next"),
  screenshot.

## Non-goals

- No search of sender names, timestamps or IPs (text only); no regular expressions; no persistent index.
- No change to storage format, encryption, wire or lock code.

## Left to the builder

- Where the search state lives (LogView or ChatApp) and how the "messages changed" check works (e.g. newest
  row id + row count for the view).
- The highlight colour, as long as it is readable on every theme.
