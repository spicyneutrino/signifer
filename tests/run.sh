#!/usr/bin/bash
# Runs the tests on every processor there is, and shows what a failing one printed.
# To leave files out, name them: tests/run.sh test_ui
cd "$(dirname "$0")/.." || exit 1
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
    xargs -P "$(nproc)" -I{} bash -c '
        output=$(/usr/bin/python3 -W ignore -m unittest {} 2>&1) && output=${output##*$'"'\n'"'} && passed=1
        echo "{}: $output"
        [[ $passed ]]'
