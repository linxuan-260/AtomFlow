# Read-only snapshot. Never run job scripts or read user files.
export LC_ALL=C
account=$(id -un) || exit 1
printf 'ACCOUNT|%s\n' "$account"
if [ "{{MODE}}" = auto ] && command -v sinfo >/dev/null && command -v squeue >/dev/null; then
    if nodes=$(timeout 6 sinfo -Nh -o '%N|%T|%C|%m|%G' 2>/dev/null) &&
       jobs=$(timeout 6 squeue -h -u "$account" -o '%i|%T|%M|%L|%N|%C|%j' 2>/dev/null) &&
       printf '%s\n' "$nodes" | awk -F'|' 'NF >= 5 && $1 != "" && $3 ~ /^[0-9]+\// {ok=1} END {exit !ok}' &&
       printf '%s\n' "$jobs" | awk -F'|' 'NF && NF < 7 {exit 1}'; then
        echo 'MODE|slurm'
        printf '%s\n' "$nodes" | sed '/^$/d;s/^/NODE|/'
        printf '%s\n' "$jobs" | sed '/^$/d;s/^/JOB|/'
        exit 0
    fi
    echo 'WARN|slurm'
fi
echo 'MODE|ssh'
for node in {{NODES}}; do
    (
    if data=$(timeout 7 ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=3 "$node" 'bash -s' 2>/dev/null <<'REMOTE'
export LC_ALL=C
read -r load rest < /proc/loadavg
mem=$(awk '/^MemAvailable:/{print int($2/1024)}' /proc/meminfo)
gpu=$(timeout 2 nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits 2>/dev/null | paste -sd , -)
printf 'STAT|%s|%s|%s|%s\n' "$load" "$(nproc)" "$mem" "$gpu"
ps -u "$(id -u)" -o pid=,pgid=,etimes=,pcpu=,comm= | awk '$5 ~ /^(vasp.*|gpumd|nep|julia|python[0-9.]*|lmp.*|pw[.]x|gmx.*|cp2k.*|orca|abinit|qe.*)$/ || ($4+0 >= 5 && $5 !~ /^(ps|awk|bash|ssh|timeout)$/) {print $1,$2,$3,$5}' |
while read -r pid group age program; do
    cwd=$(readlink "/proc/$pid/cwd" 2>/dev/null | tr -d '\r\n|')
    printf 'PROC|%s|%s|%s|%s|%s\n' "$pid" "$group" "$age" "$program" "${cwd##*/}"
done
REMOTE
    ); then
        printf '%s\n' "$data" | awk -v n="$node" '/^(STAT|PROC)\|/{print "SSH|" n "|" $0}'
    else
        echo "DOWN|$node"
    fi
    ) &
done
wait
