"""Build the three standalone local-upload examples with Python 3."""
from pathlib import Path
from zipfile import ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parent
SCRIPT = r"""#!/usr/bin/env bash
set -eu
name=@NAME@
ticks=@TICKS@
code=@CODE@
mkdir results
printf 'tick,elapsed_target_s\n' > results/heartbeat.csv
echo "AF_START $name"
for ((i=1; i<=ticks; i++)); do
    sleep 5
    echo "$i,$((5*i))" >> results/heartbeat.csv
    echo "AF_TICK $i/$ticks"
done
if ((code)); then
    echo "AF_EXPECTED_EXIT_$code" >&2
    exit "$code"
fi
total=0
for ((i=1; i<=100; i++)); do
    total=$((total+i))
done
printf 'name,sum_1_to_100\n%s,%d\n' "$name" "$total" > results/summary.csv
echo "AF_DONE $name $total"
"""


def build():
    for name, ticks, code in [('AFcheckOK', 9, 0), ('AFcheckFail', 9, 17),
                              ('AFcheckResume', 36, 0)]:
        script = (SCRIPT.replace('@NAME@', name).replace('@TICKS@', str(ticks))
                  .replace('@CODE@', str(code)))
        with ZipFile(ROOT / (name + '.zip'), 'w') as archive:
            entry = ZipInfo('run.sh')
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, script.encode('ascii'))


if __name__ == '__main__':
    build()
