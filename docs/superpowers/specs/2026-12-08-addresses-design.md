# Hostnames, IPv4 and IPv6 for connections (v2.4.0) — design

Status: approved in conversation · 2026-12-08

## Intent

Today a connection is an IPv4 address and a port. People on home connections often have an IP that changes;
with a dynamic-DNS name (e.g. `carl.example.net`) the app should follow them wherever the name points. IPv6
addresses should work too. This is also the groundwork for later work (file transfer, relay mode), which all
address a connection.

## Decisions (user)

- A connection's address may be an **IPv4 address, an IPv6 address or a DNS hostname**.
- **Lookups only when needed** — not on a timer — to keep DNS traffic (and what an observer can see) low.
- Use the **operating system's resolver** (hosts file, Windows DNS cache, configured DNS server). No in-app
  DNS-over-HTTPS; instead the README gets a **Privacy** section: turn on Windows encrypted DNS, and use
  hostnames that don't say what they are for.

## Approaches

1. **Resolve on demand, match through a cache (picked).** Sending resolves the name (the OS does this inside
   the connect call). When a message arrives from an IP that no contact matches, every hostname contact is
   looked up once, the answers are cached ~10 minutes, and the match is retried. No traffic when idle.
2. Resolve every few minutes on a timer. Rejected: steady DNS traffic for no benefit.
3. Resolve once when the contact is added. Rejected: doesn't follow the address when it changes.

## Design

### Addresses and keys
- One module (e.g. `chatter/address.py`) owns address rules; nothing else splits keys on `:`.
  - `normalize_address(text) -> str`: strips spaces and `[ ]`; IPv4 / IPv6 via `ipaddress`
    (IPv6 compressed and lower-case; an IPv4-mapped IPv6 `::ffff:a.b.c.d` becomes `a.b.c.d`); a hostname is
    lower-cased with any trailing dot removed and must follow hostname rules (labels 1–63 of letters,
    digits, hyphen, not starting/ending with a hyphen; total ≤ 253). Raises `ValueError` otherwise. IPv6
    zone ids (`fe80::1%eth0`) are rejected (my call: link-local only, rare, and not portable).
  - `format_key(address, port) -> str`: `"[2001:db8::5]:6443"` for IPv6, `"host:6443"` otherwise.
  - `parse_key(key) -> (address, port)`: the inverse.
  - `is_ip(address) -> bool`.
- ~~Every existing `key.split(":")` uses `parse_key`.~~ Superseded in the final review: keys are opaque and
  those places use the connection's saved `(ip, port)` instead (see "Final review fixes").
- The connections table keeps its `ip` column, now holding the normalized address (no schema change there).
  ~~Existing rows are already valid IPv4 addresses.~~ Rows saved by 2.3.1 and older were never validated.

### Receiving on IPv4 and IPv6
- The server listens on both: an IPv6 socket bound to `::` with `IPV6_V6ONLY` off (dual stack). If the
  machine has no IPv6, it falls back to IPv4 on `0.0.0.0`. A busy port is still reported the same way.
- The sender's address is normalized (so an IPv4 sender arriving through the dual-stack socket as
  `::ffff:a.b.c.d` is stored and matched as `a.b.c.d`).

### Matching an incoming message to a contact
- The key ring (`chatter/keyring.py`) matches by the sender's IP as today, plus a **resolver cache** that maps
  each hostname contact to the IPs it last resolved to.
- When a message arrives from an IP that matches no contact (by literal address or cached lookup), every
  hostname contact whose cache entry is missing or older than **10 minutes** is looked up (on the server's
  handler thread, never the Tk thread; each lookup bounded to a few seconds), the cache is updated, and the
  match is retried once. Then decryption works as today (passwords are tried in order).
- The same refresh also runs when an encrypted message from a matched IP opens with none of the matched
  contacts' passwords (e.g. a hostname contact now behind another contact's router IP); the same staleness
  and a 60-second back-off after a failed lookup bound it (added during the build, accepted in review).
- A send to a hostname contact also refreshes that contact's cache entry from the IPs the connect call used
  (my call; free, no extra lookup). If that's awkward, the builder may skip it.
- Several contacts may share an IP (same router); that already works by trying their passwords.

### Messages belong to the contact, not the sender IP
- The messages table gets a new column, **`peer`**: the contact's address for messages to or from a known
  contact; the sender's IP for messages from an unknown sender. The existing `ip` column keeps what it holds
  today (the sender IP for received messages, the target address for sent ones), so hovering a name in the
  log still shows where a message came from.
- Migration: add the column and fill it from `ip` for existing rows (they are all IPv4 contacts or unknown
  senders, so `peer = ip` is exact).
- Everything that today filters or deletes by `ip` (the log for a contact, Delete Logs, undecrypted-message
  retry, `key_for_ip`) uses `peer`.
- The encryption AAD for stored fields stays as it is (it does not include `peer`), so existing data stays
  readable.

### Screens and text
- Add Connection: the first field is labelled **"Address:"** (IP or hostname); a bad address shows
  "Enter an IP address (IPv4 or IPv6) or a hostname." The port field is unchanged.
- The Connections list shows `host:port` / `[v6]:port` when there's no nickname; the log shows the nickname,
  else the address; hovering shows the time and the sender IP (`time · ip`).
- Help → How to Connect: "IP" becomes "IP or hostname"; your own addresses list includes global IPv6
  addresses as well as IPv4.
- Help → Windows Firewall: Windows rules need IP addresses, not names; the field stays IP/range only and gets
  a one-line note: "Firewall rules need an IP; for a hostname contact use their current IP (it may change)."
- README: Connections and Connecting sections updated; new **Privacy** section (Windows encrypted DNS —
  Settings > Network > DNS server assignment > Edit, 1.1.1.1 / 9.9.9.9, "Encrypted only"; non-descriptive
  hostnames; what an observer can and can't see in Direct mode); "Changes in 2.4.0"; version 2.4.0.

### Details settled after the builder check (my calls)
1. **`peer` holds the address only** (no port). The `port` column keeps today's meaning (the contact's port
   after a successful decrypt, else the sender's source port). The log view names and colours a message by
   `peer`: if a contact's key `format_key(peer, port)` matches, that contact; else the first contact (by id)
   with that address; else the bare address — the same rules as today's IP fallback, with `peer` in place of
   `ip`.
2. **The key ring decides `peer`.** `Decoded` gains the matched address: on a successful decrypt, that
   contact's address; for plaintext or undecrypted frames, the address if exactly one contact address
   matches the sender (literally or through the cache); otherwise (none, or several different addresses)
   the sender IP. `Decoded`'s API may change.
3. **Undecrypted retry** (after a password is set) looks for rows whose `peer` is the contact's address *or*
   one of its currently resolved IPs (cached; a stale entry is refreshed off the Tk thread first). A row that
   decrypts gets `peer` set to the contact's address (and its port rewritten, as today).
4. **Log for a contact and Delete Logs** stay per address (all ports), as today, using `peer`. Older rows
   filed under an IP the hostname used to point to are not pulled in (except through the retry above).
5. **Clicking a name in the log** selects the first contact (by id) whose address equals the line's `peer`;
   an unknown sender behaves as today.
6. **Sent messages** store the target address (the hostname for a hostname contact) in both `ip` and `peer`;
   their hover shows no sender IP (as today it shows the target).
7. **IPv6 fallback:** if creating the dual-stack socket, turning `IPV6_V6ONLY` off, or binding `::` fails for
   any reason other than "address in use", the server binds IPv4 `0.0.0.0` instead. "Address in use" on
   `::` is reported as a busy port with no fallback.
8. **Adding a contact** does no lookup; an unresolvable hostname is accepted (a dynamic-DNS name may not
   resolve yet). Duplicates are judged on the normalized key; a hostname and the IP it resolves to are
   different contacts.
9. `Connection.key` uses `format_key`. `Message`, `save_message` and `messages(...)` may be renamed or
   extended (tests updated). `peer` is stored in plain text for now (metadata encryption is the next
   project), so the migration needs no vault and fills `peer` from the plain `ip` column.
10. **Your IPv6 addresses** in How to Connect: global unicast only (no loopback, link-local `fe80::/10` or
    unique-local `fc00::/7`), with a note that they may change.

### Final review fixes (controller rulings)
- **Legacy rows stay usable, no data rewrite** (the stored-field AAD binds the raw `ip:port`). A connection
  key is opaque: actions look up the saved `(ip, port)` (`Connections.endpoint(key)`), the key ring keeps
  them on each entry, and `parse_key` is never called on a stored key. A legacy non-normalized hostname
  (`MyPC`) is looked up by its normalized form (`mypc`); an address that doesn't normalize is never looked up.
- `KeyRing.encode` raises `UnknownConnectionError` for a key not in the snapshot: plain text only for a
  known connection without a password.
- `Resolver.remember` (a send's connected IP) merges into a fresh entry without freshening it; a missing or
  stale entry gets the IPs but stays stale.
- An IPv6 sender matches a contact's IPv6 addresses (literal or resolved) on the /64 prefix.
- Only a sealed frame triggers a lookup; plain text or junk from an unknown IP never does.

## Non-goals

- No in-app DNS-over-HTTPS; no change to the wire format, the encryption, the lock screen or the relay plans.
- No encryption of metadata at rest yet (that is the next project, which builds on the `peer` column).
- Editing an existing contact's address (delete and re-add, as today).

## Left to the builder

- Where the resolver cache lives (key ring or a small `chatter/resolver.py`) and its exact locking.
- The per-lookup timeout value (a few seconds) and how many lookups run at once.
- Test strategy for DNS (inject a fake resolver; no real network in tests) and for IPv6 (skip cleanly where
  the machine has no IPv6).
