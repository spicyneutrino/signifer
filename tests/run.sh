#!/usr/bin/bash
# Runs the test files side by side, the largest first, and shows what a failing one printed.
# To leave files out, name them: tests/run.sh test_ui
cd "$(dirname "$0")/.." || exit 1
jobs=$(nproc)
ls -S tests/test_*.py | sed 's#/#.#; s/\.py$//' | grep -vxF "$(printf 'tests.%s\n' "$@")" |
    xargs -P $((jobs < 8 ? jobs : 8)) -I{} bash -c '
        output=$(/usr/bin/python3 -W ignore -m unittest {} 2>&1) && output=${output##*$'"'\n'"'} && passed=1
        echo "{}: $output"
        [[ $passed ]]'
