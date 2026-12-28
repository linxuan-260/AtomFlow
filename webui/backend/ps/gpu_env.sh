# Read only the system profile's library search path. Isolate shell options,
# working directory, startup messages and stdin from the SSH launch protocol.
if [ -r /etc/profile ]; then
    af_libs=$(timeout 5 bash --noprofile --norc -c '
        . /etc/profile >/dev/null
        printf "%s" "${LD_LIBRARY_PATH-}"
    ' </dev/null 2>/dev/null) || af_libs=
    IFS=: read -r -a af_dirs <<< "$af_libs"
    for af_dir in "${af_dirs[@]}"; do
        # Never add empty/relative entries (which can load from the task directory).
        [[ "$af_dir" == /* && -d "$af_dir" ]] || continue
        case ":${LD_LIBRARY_PATH-}:" in
            *":$af_dir:"*) continue ;;
        esac
        export LD_LIBRARY_PATH="${LD_LIBRARY_PATH:+$LD_LIBRARY_PATH:}$af_dir"
    done
    unset af_libs af_dir af_dirs
fi
