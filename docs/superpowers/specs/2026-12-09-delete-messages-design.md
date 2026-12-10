# Delete messages (v2.8.0) — design

## Why

Auto-delete removes everything older than a contact's rule, and Keep protects single messages from it. There is
no way to remove *specific* messages now while keeping the rest. The user wants to pick messages — one, or a
range — and delete them, with kept messages always staying.

## Goals

- Right-click a log line → delete that message.
- Highlight a range of lines in the log → right-click → delete every message in it.
- A message marked Keep is never deleted by this: it is skipped, silently apart from the confirm text.
- Deleted means gone from this database (and the stored received file of a file message), the same way
  Delete Logs removes rows.

## Non-goals

- Deleting the other side's copy. Nothing new goes on the wire; the confirm says only your copy is deleted.
- A new selection mode (checkboxes, Ctrl-click lists). The log's own text highlight is the selection.
- Undo.

## Anti-goals

- Deleting a kept message in any path (single, range, or a Keep flag set between opening the menu and saving).
- Deleting while locked.

## Approaches

1. **Text highlight as the range (picked).** The log is a read-only `tk.Text`; dragging (or Ctrl+A) already
   highlights text, and every line carries its message's tag. Right-click inside the highlight acts on every
   message the highlight touches. No new UI to learn; small change in `log_view.py`.
2. **Click-to-mark mode.** Click lines to toggle a mark, then delete the marked set. More precise for scattered
   messages, but a new mode with its own state and drawing, and it fights the existing click-to-pick-recipient.
3. **"Delete older/newer than this".** One right-click deletes everything before or after a line. Fast, but not
   a range, and too easy to over-delete.

The user chose a range; approach 1 gives it with the least new surface.

## Behavior

- **Which messages:** with a highlight that touches at least one message and the right-click inside it, the
  action covers every message any part of the highlight touches. Otherwise it covers the clicked message.
  Notice lines (no message) are ignored.
- **Menu item** (below Keep, and below Delete file on a file line): `Delete message…` for one message,
  `Delete N messages…` where N counts the non-kept messages covered. If every covered message is kept, the
  item shows `Delete message…` and is disabled.
- **Confirm:** `Delete this message? Only your copy is deleted.` or `Delete N messages? Only your copy is
  deleted.`, plus ` K kept message(s) are skipped.` when the range had kept ones. Nothing happens while locked,
  and the lock is checked again after the dialog (the idle lock may fire while it is open).
- **Delete:** the storage deletes, in one write, each covered row that is still not kept when it reads it
  (Keep is re-checked from the stored row, not the menu's copy), with secure delete on, as `delete_message`
  does. The stored files of deleted file rows go too (best effort; the sweep catches leftovers), then
  `files.prune()` stops their transfers without telling anyone, as Delete Logs does. The log redraws, and
  the search cache is dropped.
- **Selection lost on redraw:** a new message redraws the log and clears the highlight; the menu acts on the
  messages captured when it opened.

## Constraints

- Version 2.8.0 (`APP_VERSION`), README "Changes in 2.8.0" above 2.7.1.
- Nothing new on the wire or in the on-disk format.
- Tests off-screen (`tk_root`), commands only through `.superpowers/sdd/quiet.py`.

## Left to the builder

- Names of the new storage method and LogView callback, and where the "covered messages" helper lives.
- Exact wording of the singular/plural kept clause.
