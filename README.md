# pychatter
Python Chat Client so everything not going through big data collection server.

## etc

- Run the pychatter.py after installing the requirements.txt
- Tested only on windows 11 currently
- Needs ip exposed if routing it, of course.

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

  
