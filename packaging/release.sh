#!/usr/bin/bash
# For the maintainer: makes and signs the files that installed copies update from, out of the current commit.
# Usage: release.sh PRIVATE_KEY [FOLDER]    puts signifer-X.Y.Z.tar.gz and its .sig in FOLDER, or here
set -euo pipefail

fail() { echo "release.sh: $1" >&2; exit 1; }

[[ $# -eq 1 || $# -eq 2 ]] || fail "usage: release.sh PRIVATE_KEY [FOLDER]"
[[ -f $1 ]] || fail "no such key: $1"
key=$(realpath "$1")
folder=$(realpath -e "${2:-.}")
cd "$(dirname "$(realpath "$0")")/.."
[[ -z $(git status --porcelain --untracked-files=no) ]] || fail "commit your changes first"

version=$(sed -n 's/^__version__ = "\(.*\)"$/\1/p' signifer/__init__.py)
file=$folder/signifer-$version.tar.gz
rm -f "$file" "$file.sig"
trap 'rm -f "$file" "$file.sig"' ERR
git archive --prefix="signifer-$version/" -o "$file" HEAD
ssh-keygen -Y sign -f "$key" -n signifer-release "$file"
# Checked as an installed copy does, so a wrong key fails here and not for every user.
PYTHONPATH=$PWD /usr/bin/python3 -m signifer.update verify "$file"
echo "Ready: $file and $file.sig"
