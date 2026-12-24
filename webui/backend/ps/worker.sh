# Invoked over SSH. The outer shell returns only after the detached worker exists.
cd {{DIR}} || exit 1
nohup bash -c '
    command=$(printf %s "$1" | base64 -d) || exit 125
    bash -c "$command"
    rc=$?
    printf "%s\n" "$rc" > .atomflow-exit.tmp && mv -f .atomflow-exit.tmp .atomflow-exit
    exit "$rc"
' atomflow-worker '{{B64}}' > atomflow_run.log 2>&1 < /dev/null &
echo "PID=$!"
