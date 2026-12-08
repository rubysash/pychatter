# Hostnames, IPv4 and IPv6 (v2.4.0) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A connection's address may be IPv4, IPv6 or a hostname; hostnames are followed through on-demand lookups; messages are filed under the contact (`peer`), not the sender IP; the server listens on IPv4 and IPv6.

**Architecture:** A pure `chatter/address.py` owns address rules and key formatting. `chatter/resolver.py` caches hostname → IPs with on-demand, bounded lookups. `KeyRing` matches a sender IP to contacts by literal address or cached lookup and reports the contact's address as `Decoded.peer`. Storage gains a `peer` column (migrated from `ip`) used by every per-contact query. `ChatServer` binds dual-stack `::` with an IPv4 fallback and normalizes sender addresses. The app replaces every `key.split(":")` with `parse_key`.

**Tech Stack:** Python 3.13 (`ipaddress`, `socket`), Tkinter + ttkbootstrap 1.10.1, SQLite, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-12-08-addresses-design.md` (read its "Details settled" section — it answers most edge cases).

## Global Constraints

- Run with the venv: `.venv/Scripts/python.exe -m pytest -q`, the other order `.venv/Scripts/python.exe -m pytest tests/test_app_lock.py tests/test_app.py -q`, and `.venv/Scripts/python.exe -m ruff check .` (line length 110). Windows, Git Bash; LF endings (pychatter.py is CRLF — leave it). Baseline: 425 passed, 12 skipped.
- **No real network in tests** beyond loopback: DNS is injected (fake lookup functions). IPv6 tests use `::1` and `pytest.skip` when the machine has no IPv6 (`socket.has_ipv6` false or binding `::1` fails).
- Key format: `"[2001:db8::5]:6443"` for IPv6, `"host:6443"` / `"1.2.3.4:6443"` otherwise. Nothing outside `chatter/address.py` splits keys on `:`.
- Cache lifetime `RESOLVE_TTL_SECONDS = 600`; each lookup bounded (`RESOLVE_TIMEOUT_SECONDS = 3`); lookups never run on the Tk thread.
- Copy: Add Connection label `Address:`; bad address error `Enter an IP address (IPv4 or IPv6) or a hostname.`; firewall note `Firewall rules need an IP; for a hostname contact use their current IP (it may change).`
- No change to the wire format, the encryption (stored-field AAD unchanged — it does not include `peer`), the lock screen, or relay plans. `peer` is stored in plain text.
- Every commit message ends with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- `APP_VERSION = "2.4.0"` (Task 6).

## Review Focus

1. **A hostname contact whose IP changed** → a message from the new IP is matched after one refresh, decrypts, and is filed under the contact's address. Test in Task 3 (key ring) and Task 5 (end to end).
2. **A hostname contact and an IP contact behind the same router IP** → an encrypted message is filed under whichever contact's password opens it; a plaintext one from that IP is filed under the sender IP (ambiguous). Test in Task 3.
3. **DNS failing or hanging** → the message is still saved (under the sender IP), the Tk thread never blocks, the lookup gives up after the timeout. Test in Task 3.
4. **Upgrading an existing database** → every old message gets `peer = ip`; a contact's log and Delete Logs show/delete exactly what they did before. Test in Task 2.
5. **IPv6 end to end on loopback** → add `::1` contact, key `"[::1]:<port>"`, send to self, the message arrives (sender normalized to `::1`) and is filed under that contact. Test in Task 5 (skip without IPv6).

---

### Task 1: Address rules and keys

**Files:**
- Create: `chatter/address.py`, `tests/test_address.py`

**Interfaces:**
- Produces: `normalize_address(text: str) -> str` (raises `ValueError`), `is_ip(address: str) -> bool`, `format_key(address: str, port: int) -> str`, `parse_key(key: str) -> tuple[str, int]` (raises `ValueError` on a malformed key), `ADDRESS_ERROR = "Enter an IP address (IPv4 or IPv6) or a hostname."`.

- [ ] **Step 1: Write failing tests** (`tests/test_address.py`):
  - `test_normalize_ipv4`: `" 192.168.1.5 "` → `"192.168.1.5"`.
  - `test_normalize_ipv6`: `"2001:DB8:0:0::5"` → `"2001:db8::5"`; `"[2001:db8::5]"` → `"2001:db8::5"`; `"::ffff:10.0.0.8"` → `"10.0.0.8"`.
  - `test_normalize_hostname`: `"Carl.Example.NET."` → `"carl.example.net"`; `"localhost"` accepted.
  - `test_rejects_bad_addresses`: each of `""`, `"-bad.com"`, `"bad-.com"`, `"a..b"`, `"under_score.com"`, `"x" * 64 + ".com"`, `"a." * 127 + "com"` (> 253), `"fe80::1%eth0"`, `"1.2.3.4:80"`, `"http://x.com"` raises `ValueError`.
  - `test_keys_round_trip`: for `("1.2.3.4", 6443)`, `("carl.example.net", 7000)`, `("2001:db8::5", 6443)`, `("::1", 1)` → `parse_key(format_key(a, p)) == (a, p)`; `format_key("2001:db8::5", 6443) == "[2001:db8::5]:6443"`.
  - `test_parse_key_rejects`: `"no-port"`, `"1.2.3.4:"`, `"[::1]6443"`, `"2001:db8::5:6443"` (unbracketed IPv6) raise `ValueError`.
  - `test_is_ip`: True for `"1.2.3.4"`, `"::1"`; False for `"carl.example.net"`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_address.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** `chatter/address.py` with `ipaddress` for IPs and a hostname regex per the spec.
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(address): IPv4 / IPv6 / hostname rules and keys`.

### Task 2: Storage — `peer` column and contact-keyed queries

**Files:**
- Modify: `chatter/storage.py`, `tests/test_storage.py`

**Interfaces:**
- Consumes: Task 1 `format_key`.
- Produces:
  - `Connection.key` → `format_key(self.ip, self.port)`.
  - `Message.peer: str = ""` (dataclass field; `save_message` stores `msg.peer or msg.ip`).
  - `messages(peer: str | None = None, limit: int = 100)` filters `WHERE peer = ?` (renamed parameter).
  - `undecrypted_messages(peers: list[str]) -> list[Message]` (rows whose `peer` is any of `peers`).
  - `resolve_message(msg_id, text, port, peer: str)` also sets `peer`.
  - `delete_messages_for_peer(peer: str) -> int` (replaces `delete_messages_for_ip`).
  - `key_for_peer(peer: str) -> str | None` (replaces `key_for_ip`; first contact by id with that address).
  - `init_schema()` adds `peer TEXT` to an existing `messages` table and fills it from `ip` where NULL; adds an index on `messages(peer)`.
- Callers in app.py are updated in Task 5; keep the app working in this task by updating the call sites minimally (`messages(ip)` → `messages(peer=ip)` etc.).

- [ ] **Step 1: Write failing tests:**
  - `test_upgrade_fills_peer_from_ip` (**Review Focus 4**): build a DB with the pre-2.4 `messages` schema (no `peer`) containing rows for two IPs, run `init_schema()` → every row's `peer == ip`; `messages(peer=ip)` returns the same rows as the old IP filter; `delete_messages_for_peer(ip)` deletes exactly those.
  - `test_peer_defaults_to_ip_and_can_differ`: save `Message(..., ip="73.1.2.3", peer="carl.example.net")` and one without peer → filters by peer return each correctly; hover data `ip` still `"73.1.2.3"`.
  - `test_undecrypted_by_peers_and_resolve_sets_peer`: undecrypted row with `peer="73.1.2.3"`; `undecrypted_messages(["carl.example.net", "73.1.2.3"])` finds it; `resolve_message(id, "hi", 7000, "carl.example.net")` → row now `peer="carl.example.net"`, port 7000, text readable.
  - `test_ipv6_connection_key`: `save_connection("2001:db8::5", 6443, ...)` → `connections()[0].key == "[2001:db8::5]:6443"`; `key_for_peer("2001:db8::5") == "[2001:db8::5]:6443"`.
  - Existing storage tests updated for the renames.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_storage.py -q` → FAIL.
- [ ] **Step 3: Implement** (AAD helpers unchanged).
- [ ] **Step 4: Run** storage tests, full suite, ruff → PASS.
- [ ] **Step 5: Commit** `feat(storage): messages filed by peer; IPv6-aware connection keys`.

### Task 3: Resolver and key-ring matching

**Files:**
- Create: `chatter/resolver.py`, `tests/test_resolver.py`
- Modify: `chatter/keyring.py`, `tests/test_keyring.py`

**Interfaces:**
- Consumes: Task 1 `normalize_address`, `is_ip`.
- Produces:
  - `lookup_host(host: str) -> frozenset[str]`: OS lookup (`socket.getaddrinfo(host, None, type=SOCK_STREAM)`), results normalized; raises `OSError` on failure.
  - `class Resolver(lookup=lookup_host, ttl=RESOLVE_TTL_SECONDS, timeout=RESOLVE_TIMEOUT_SECONDS, clock=time.monotonic)`: `cached(host) -> frozenset[str]` (last answer, possibly stale, never looks up); `is_stale(host) -> bool`; `refresh(hosts: Iterable[str]) -> None` (looks up only the stale ones, each bounded by `timeout` — a hung lookup is abandoned, its old answer kept; thread-safe); `remember(host, ips)`.
  - `KeyRing(resolver: Resolver | None = None)`; `Decoded.peer: str` (new field). `decode(ip, data, now)`: candidates = contacts whose address equals `ip` plus hostname contacts whose cached IPs contain `ip`; if none and some hostname contact is stale → `resolver.refresh(stale)` once and recompute. `peer` per the spec ("Details settled" 2). `KeyRing.addresses_for(key) -> list[str]` (the contact's address plus its cached IPs — for the retry in Task 5). `KeyRing.note_sent(key, ips)` → `resolver.remember` for hostname contacts (optional; skip if Task 4 doesn't expose IPs).

- [ ] **Step 1: Write failing tests** (fake lookup functions, fake clock):
  - `test_resolver_caches_until_ttl`: lookup called once within 600 s, again after.
  - `test_resolver_timeout_keeps_old_answer` (**Review Focus 3**): a lookup that blocks on an Event → `refresh` returns within ~timeout (use a short timeout in the test), `cached` still the old answer; nothing raised.
  - `test_failed_lookup_keeps_old_answer`: lookup raises `OSError` → old answer kept.
  - `test_hostname_contact_followed_after_ip_change` (**Review Focus 1**): contact `carl.example.net:7000` with a password; resolver says `1.1.1.1`; a frame sealed for Carl arrives from `2.2.2.2` → lookup now returns `2.2.2.2` → `Decoded.status == "success"`, `peer == "carl.example.net"`, lookup called once.
  - `test_shared_router_ip` (**Review Focus 2**): IP contact `5.5.5.5:6443` (password A) and hostname contact resolving to `5.5.5.5` (password B): frame sealed with B → `peer` = the hostname; plaintext from `5.5.5.5` → `peer == "5.5.5.5"` (ambiguous → sender IP).
  - `test_unknown_sender_peer_is_ip`: no match → `peer == ip`, status as today.
  - `test_no_lookup_when_literal_match`: IP contact matches → lookup never called.
  - Existing key-ring tests keep passing (add `peer` expectations where useful).
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_resolver.py tests/test_keyring.py -q` → FAIL.
- [ ] **Step 3: Implement.** Lookups run on the calling (server handler) thread with the timeout enforced via a worker thread + join; document "never call from the Tk thread".
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(keyring): follow hostname contacts through an on-demand resolver`.

### Task 4: Dual-stack server and normalized senders

**Files:**
- Modify: `chatter/network.py`, `tests/test_network.py`

**Interfaces:**
- Consumes: Task 1 `normalize_address`.
- Produces: `ChatServer.start(port) -> int` binds `::` dual-stack (IPV6_V6ONLY 0); falls back to IPv4 `0.0.0.0` when IPv6 is unavailable (any failure creating the socket, clearing V6ONLY, or binding `::` other than "address in use"); "address in use" raises as today. `on_message(ip, port, data)` receives the normalized sender address (IPv4-mapped → IPv4). `ChatServer.ipv6: bool` (True when dual-stack). `send_message(host, port, data, timeout) -> str` returns the peer IP actually connected (`sock.getpeername()[0]`, normalized) — used by Task 5 for `note_sent` (optional).

- [ ] **Step 1: Write failing tests:**
  - `test_ipv4_sender_normalized`: start on port 0, send from `127.0.0.1` → callback ip `"127.0.0.1"` (not `::ffff:127.0.0.1`).
  - `test_ipv6_loopback` (skip without IPv6): send to `("::1", port)` → callback ip `"::1"`.
  - `test_falls_back_to_ipv4`: monkeypatch socket creation for `AF_INET6` to raise `OSError` → server starts, IPv4 send works, `ipv6 is False`.
  - `test_busy_port_still_raises`: second server on the same port raises `OSError` (both stacks).
  - `test_send_message_returns_peer_ip`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_network.py -q` → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS; full suite + ruff → PASS.
- [ ] **Step 5: Commit** `feat(network): listen on IPv4 and IPv6; normalized sender addresses`.

### Task 5: App wiring — peer everywhere, hostname/IPv6 contacts

**Files:**
- Modify: `chatter/app.py`, `chatter/messaging.py`, `chatter/connections.py`, `chatter/log_view.py`, `chatter/add_connection_dialog.py`, `tests/test_app.py`, `tests/test_app_lock.py`, `tests/test_messaging.py`, `tests/test_log_view.py`, `tests/test_add_connection_dialog.py`

**Interfaces:**
- Consumes: Tasks 1–4 (`parse_key`, `format_key`, `normalize_address`, `ADDRESS_ERROR`, storage peer API, `Resolver`, `KeyRing(resolver)`, `Decoded.peer`, `KeyRing.addresses_for`, `send_message -> str`).
- Produces: received messages saved with `peer = decoded.peer`; sent messages with `peer = target address`; `ChatApp` builds one `Resolver` and passes it to `KeyRing`; `retry_undecrypted(key)` takes the contact key and uses `keyring.addresses_for(key)` (refreshing a stale hostname off the Tk thread first, then running the retry back on the Tk thread); log filter / Delete Logs / click use `peer` (`messages(peer=address)`, `delete_messages_for_peer`, `key_for_peer`); `LogView.show` names/colours by `peer` per spec "Details settled" 1 and passes `message.peer` to the click callback; `Connections.add` normalizes the address (`ADDRESS_ERROR` on failure) and builds keys with `format_key`; no `split(":")` left on keys anywhere in chatter/.
- Add Connection label `IP:` → `Address:`.

- [ ] **Step 1: Write failing tests:**
  - `test_add_hostname_and_ipv6_contacts`: add `Carl.Example.NET.` / `7000` → key `carl.example.net:7000`; add `2001:DB8::5` / `6443` → key `[2001:db8::5]:6443`, listed as such; `bad_host_` → `showerror` with `ADDRESS_ERROR`, dialog stays open.
  - `test_hostname_contact_message_filed_under_contact` (**Review Focus 1**, end to end): app with a fake resolver mapping `carl.test` → `127.0.0.1`; contact `carl.test:<port>` with a password; a frame sealed for Carl sent from loopback to the app's server → log for Carl shows it; hover/ip is `127.0.0.1`; selecting Carl shows it; Delete Logs for Carl removes it.
  - `test_ipv6_contact_end_to_end` (**Review Focus 5**, skip without IPv6): contact `::1:<server port>` (via `format_key`) → send → arrives and is filed under `::1`.
  - `test_retry_uses_resolved_ips`: undecrypted message from `127.0.0.1`; add hostname contact resolving there and set its password → the message becomes readable and is filed under the hostname.
  - `test_click_selects_hostname_contact`; `test_send_to_hostname_uses_target_peer`.
  - Existing tests updated for renamed storage calls and `Address:`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -m pytest tests/test_app.py tests/test_app_lock.py tests/test_messaging.py tests/test_log_view.py tests/test_add_connection_dialog.py -q` → FAIL.
- [ ] **Step 3: Implement.** Confirm with `grep -rn 'split(":")' chatter/` that only `chatter/address.py` parses keys.
- [ ] **Step 4: Run** the touched tests, full suite, the other order, ruff → PASS; focus tests in touched files once with `PYCHATTER_FOCUS_TESTS=1`.
- [ ] **Step 5: Commit** `feat(ui): hostname and IPv6 contacts; messages filed under the contact`.

### Task 6: Help text, firewall note, README Privacy, version 2.4.0

**Files:**
- Modify: `chatter/connect_help.py`, `chatter/firewall_help.py`, `chatter/config.py`, `README.md`, `tests/test_connect_help.py`, `tests/test_firewall_help.py`, `docs/images/add-connection-dialog.png`

- [ ] **Step 1: Write failing tests:** connect help says "IP or hostname" where it said "IP" for the other person's address; `local_ips()` (or a new `local_addresses()`) returns IPv4 plus global-unicast IPv6 only — test the filter with injected address lists (`fe80::1`, `fd00::1`, `::1` excluded; `2001:db8::5`… treat documentation ranges as global for the test, or use a real-looking global like `2600::1`); every help line still fits `HELP_COLUMNS`; the firewall dialog shows the exact note from Global Constraints.
- [ ] **Step 2: Run** those tests → FAIL. **Step 3: Implement.**
- [ ] **Step 4: README:** Connections and Connecting sections (address may be IP or hostname; IPv6 written as `[addr]:port`); new **Privacy** section per the spec (Windows encrypted DNS steps; non-descriptive hostnames; what an observer can and can't see in Direct mode — content encrypted, but your IP talking to theirs is visible; relay mode later hides that); update "Working now" / "What's next" (move "hostnames/IPv6" into Working now; next: privacy at rest + Erase + auto-delete, then file transfer, then removing the `PCE2` marker, then relay mode); "Changes in 2.4.0"; wrap ~110 columns. `APP_VERSION = "2.4.0"`.
- [ ] **Step 5: Screenshot:** regenerate the Add Connection dialog image (label `Address:`, sample `carl.example.net`) and the main window (title v2.4.0) with the session helper `shot_all.py` in `C:/Users/User/AppData/Local/Temp/claude/s/031062234625/scratchpad/` (run with `PYTHONPATH` set to the worktree; throwaway temp DB); look at them.
- [ ] **Step 6: Run** full suite + ruff → PASS. **Commit** `docs: v2.4.0 hostnames / IPv6, Privacy section`.
