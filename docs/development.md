# Development

Read [CONTRIBUTING.md](../CONTRIBUTING.md) first.

## Run the tests

```sh
tests/run.sh
```

## Try the app with simulated hardware

Stop the installed service first, because only one copy can run:

```sh
systemctl --user stop signifer
/usr/bin/python3 -m signifer.service --fake
/usr/bin/python3 -m signifer.ui    # in a second terminal
```

`packaging/install.sh --no-start` copies the files without starting the service. The log is in
`journalctl --user -u signifer`.

## Build the packages

**RPM,** on Fedora, as a normal user:

```sh
sudo dnf install rpm-build rpmdevtools
sudo dnf builddep packaging/signifer.spec
rpmdev-setuptree
version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' signifer/__init__.py)
git archive --prefix=signifer-$version/ -o ~/rpmbuild/SOURCES/signifer-$version.tar.gz HEAD
rpmbuild -ba packaging/signifer.spec
```

**deb,** on Debian 13 or Ubuntu 26.04: `packaging/build-deb.sh`

**Arch:** `makepkg` in `packaging`

COPR builds the RPM with [.copr/Makefile](../.copr/Makefile). The openSUSE Build Service builds the deb with
[packaging/debian](../packaging/debian).

## Make a release

Installed copies update only from releases with a signed `signifer-X.Y.Z.tar.gz`. The key that signs them is not in this
repository. Its public half is `KEY` in [update.py](../signifer/update.py).

1. Set the new version in these files, and merge that. A test checks that they agree.
   - `signifer/__init__.py`
   - `packaging/signifer.spec`
   - `packaging/PKGBUILD`
   - `packaging/debian/signifer.dsc` and `packaging/debian/debian.changelog`
   - `packaging/io.github.spicyneutrino.Signifer.metainfo.xml`
2. In an up-to-date and clean checkout of `main`, make and sign the two files. This also checks them as an installed copy
   would:

   ```sh
   out=$(mktemp -d)
   packaging/release.sh /path/to/private-key "$out"
   ```

3. In the same terminal, write what changed in a file. The window shows it as plain text, without the signs for headings, bold
   and links, and only the first 10,000 characters. Then publish both files together with the release:

   ```sh
   gh release create vX.Y.Z --target "$(git rev-parse HEAD)" --title "Signifer X.Y.Z" --notes-file notes.md \
       "$out"/signifer-X.Y.Z.tar.gz "$out"/signifer-X.Y.Z.tar.gz.sig
   ```

Drafts, pre-releases and tags that are not exactly `vX.Y.Z` are not offered. Without both files, the window shows the version but
cannot install it.
