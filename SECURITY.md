# Security

Please report a security problem in private, with
[this form](https://github.com/spicyneutrino/signifer/security/advisories/new), not in a public issue. Say what someone
could do with it, how to repeat it, and which version you use. Leave out serial numbers and other private data.

Only the latest release gets fixes. This is a project by one person in their free time, so an answer can take a while.

These parts matter most:

- `packaging/signifer-helper`, which runs as root after your password
- `packaging/typing`, which reads the keyboard for lighting that follows typing
- the `setup-*.sh` scripts, which install both
- `signifer/update.py`, which downloads and installs new versions

Other programs in your own account can control Signifer and read its settings. That is known, and
[explained in the guide](docs/guide.md#privacy-and-access).
