# pychatter
Python Chat Client so everything not going through big data collection server.

## etc

- Run the pychatter.py after installing the requirements.txt
- Tested only on windows 11 currently
- Needs ip exposed if routing it, of course.

## Layout

- `pychatter.py` - entry point (`main()`)
- `chatter/` - the app package: `app.py` (ChatApp), `storage.py` (SQLite), `network.py` (TCP transport),
  `messaging.py`, `sound.py`, plus the UI pieces (`log_view.py`, `connection_list.py`, `connection_form.py`,
  `server_panel.py`, `widgets.py`, ...)
- `tests/` - pytest suite
- `tools/` - standalone helper scripts (wav generator, DB dumper, ...), not used by the app
  (`db_manager.py` is experimental). Run them from the repo root, e.g. `python tools/make_wavs.py`;
  they need `requirements-dev.txt`.

## Run tests

```
pip install -r requirements-dev.txt
python -m pytest -q
```

## Lint

```
python -m ruff check .
```

## Windows Firewall

Your server listens on TCP port 6443 by default ("Your Server" > Listen Port). To let a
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
- refactor
- send files

  
