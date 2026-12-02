    cat > /usr/local/bin/harness-disk-guard.new <<'HARNESS_DISK_GUARD'
    #!/bin/bash
    used() { df --output=pcent / | tail -n 1 | tr -dc '0-9'; }
    avail() { df --output=avail -k / | tail -n 1 | tr -dc '0-9'; }
    before=$(used)
    [ "${before:-0}" -ge 85 ] || exit 0
    start=$(avail)
    apt-get clean >/dev/null 2>&1
    journalctl --vacuum-size=64M >/dev/null 2>&1
    for home in /root /home/hermes; do
      [ -d "$home" ] || continue
      if [ -d "$home/.cache" ]; then
        find "$home/.cache" -mindepth 1 -maxdepth 1 ! -name huggingface ! -name whisper -exec rm -rf {} + 2>/dev/null
      fi
      rm -rf "$home/.npm/_cacache" 2>/dev/null
      for folder in "$home/downloads" "$home/uploads"; do
        [ -d "$folder" ] && find "$folder" -type f -mtime +7 -delete 2>/dev/null
      done
    done
    find /tmp /var/tmp -type f -mtime +2 -delete 2>/dev/null
    after=$(used)
    freed=$(( ( $(avail) - start ) / 1024 ))
    echo "diskguard: before=$before after=$after freed_mb=$freed" | /usr/local/bin/harness-log
    HARNESS_DISK_GUARD
    chmod 755 /usr/local/bin/harness-disk-guard.new
    mv /usr/local/bin/harness-disk-guard.new /usr/local/bin/harness-disk-guard
    harness_units_changed=0
    harness_unit() {
      mkdir -p "$(dirname "$1")"
      if ! printf '%s' "$2" | cmp -s - "$1"; then
        printf '%s' "$2" > "$1"
        harness_units_changed=1
      fi
    }
    harness_unit /etc/systemd/system/harness-disk-guard.service "[Unit]
    Description=Free disk space in the agent VM when it runs low
    [Service]
    Type=oneshot
    ExecStart=/usr/local/bin/harness-disk-guard
    "
    harness_unit /etc/systemd/system/harness-disk-guard.timer "[Unit]
    Description=Check the agent VM disk every 10 minutes
    [Timer]
    OnBootSec=2min
    OnUnitActiveSec=10min
    [Install]
    WantedBy=timers.target
    "
    harness_unit /etc/systemd/system/hermes-gateway.service.d/90-harness-memory.conf "[Service]
    OOMPolicy=continue
    OOMScoreAdjust=-800
    MemoryHigh=85%
    MemoryMax=92%
    "
    if [ "$harness_units_changed" = 1 ]; then
      systemctl daemon-reload
      echo "memory: tasks now run under a memory cap; an out-of-memory task is stopped instead of the agent" | /usr/local/bin/harness-log
    fi
    systemctl enable --now harness-disk-guard.timer >/dev/null 2>&1 || true
    systemctl stop harness-oom-adjust.service >/dev/null 2>&1 || true
    systemd-run --unit=harness-oom-adjust --quiet /bin/bash -c 'while true; do main=$(systemctl show -p MainPID --value hermes-gateway.service); procs=/sys/fs/cgroup/system.slice/hermes-gateway.service/cgroup.procs; if [ -r "$procs" ]; then while read -r pid; do [ "$pid" = "$main" ] && continue; cmd=$(tr "\0" " " < /proc/$pid/cmdline 2>/dev/null); case "$cmd" in *harness_mcp.py*|*harness_widgets.py*) continue;; esac; [ "$(cat /proc/$pid/oom_score_adj 2>/dev/null)" = "500" ] || echo 500 > /proc/$pid/oom_score_adj 2>/dev/null; done < "$procs"; fi; sleep 3; done' || true
