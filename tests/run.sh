#!/usr/bin/bash
# Runs the tests on the processors that are free when it starts, and shows what a failing one printed.
# To leave files out, name them: tests/run.sh test_ui
cd "$(dirname "$0")/.." || exit 1

used() { awk '/^cpu /{all=$2+$3+$4+$5+$6+$7+$8+$9; print all, all-$5-$6}' /proc/stat; }
read -r all busy < <(used); sleep 0.5; read -r all2 busy2 < <(used)
jobs=$(nproc) every=$(nproc --all)
idle=$((every - (every * (busy2 - busy) + (all2 - all) / 2) / (all2 - all)))
read -r quota period 2>/dev/null </sys/fs/cgroup/cpu.max || quota=max  # a container's limit, which nproc leaves out
[[ $quota != max ]] && ((quota / period < jobs)) && jobs=$((quota / period))
((idle < jobs)) && jobs=$idle
((jobs > 0)) || jobs=1
export PYTHON_CPU_COUNT=$jobs  # test_ui starts its sessions by this
echo "Running $jobs at a time" >&2

slow=(tests.test_matching tests.test_update tests.test_packaging)  # these are split into single tests
{
    /usr/bin/python3 -W ignore - "${slow[@]}" <<'PYTHON' || printf '%s\n' "${slow[@]}"
import sys
import unittest
sys.path.insert(0, "")
for case in unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:]):
    for group in case:
        for test in group if isinstance(group, unittest.TestSuite) else [group]:
            print(test.id())
PYTHON
    ls -S tests/test_*.py | sed 's#/#.#; s/\.py$//' | grep -vxF "$(printf '%s\n' "${slow[@]}")"
} | grep -vE "^tests\.($(IFS='|'; echo "$*"))(\.|$)" |
    nice xargs -P "$jobs" -I{} bash -c '
        output=$(/usr/bin/python3 -W ignore -m unittest {} 2>&1) && output=${output##*$'"'\n'"'} && passed=1
        echo "{}: $output"
        [[ $passed ]]'
