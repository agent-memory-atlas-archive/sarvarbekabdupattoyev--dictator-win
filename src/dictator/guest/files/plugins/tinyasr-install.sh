ROOT=/opt/tinyasr
STAGE="$ROOT/stage"
VAD=silero_vad.onnx

for name in $MODELS; do case "$name" in *[!a-z-]*) fail "bad model name $name" ;; esac; done

report "plugin tinyasr: installing the Rust toolchain"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends cargo git ca-certificates socat >>"$LOG" 2>&1 || fail "apt packages"
if [ "$COMMIT" = latest ]; then
  report "plugin tinyasr: looking for the latest version"
  COMMIT=$(git ls-remote "$REPO" HEAD 2>>"$LOG" | awk 'NR == 1 {print $1}')
  [ -n "$COMMIT" ] || fail "couldn't find the latest version"
fi
case "$COMMIT" in *[!0-9a-f]*|"") fail "the commit must be a full hash" ;; esac
[ "${#COMMIT}" = 40 ] || fail "the commit must be a full hash"
BUILD="$ROOT/builds/$COMMIT"
rust=$(rustc --version 2>/dev/null | awk '{print $2}')
major=${rust%%.*}; rest=${rust#*.}; minor=${rest%%.*}
{ [ "${major:-0}" -gt 1 ] || { [ "${major:-0}" = 1 ] && [ "${minor:-0}" -ge 85 ]; }; } || fail "rustc ${rust:-missing} is older than 1.85"
command -v cc >/dev/null 2>&1 || fail "no linker"
command -v gzip >/dev/null 2>&1 || fail "no gzip"

report "plugin tinyasr: fetching commit $COMMIT"
rm -rf "$STAGE"
mkdir -p "$STAGE/fetch" "$ROOT/builds" || fail "stage folder"
patterns="/Cargo.toml /LICENSE /src/ /models/$VAD.gz"
for name in $MODELS; do patterns="$patterns /models/$name.tzf.gz"; done
(
  cd "$STAGE/fetch" || exit 1
  git init -q . || exit 1
  git remote add origin "$REPO" || exit 1
  git sparse-checkout set --no-cone $patterns || exit 1
  git -c protocol.version=2 fetch -q --depth 1 --filter=blob:none origin "$COMMIT" || exit 1
  git checkout -q --detach FETCH_HEAD || exit 1
  [ "$(git rev-parse HEAD)" = "$COMMIT" ] || exit 1
) >>"$LOG" 2>&1 || fail "fetch of $COMMIT"

report "plugin tinyasr: checking the files"
cd "$STAGE/fetch" || fail "stage folder"
[ -z "$(find . -path ./.git -prune -o \( -type l -o -name build.rs -o -name .cargo -o -name Cargo.lock \) -print)" ] || fail "unexpected file in the source"
[ -z "$(find src -type f ! -name '*.rs')" ] || fail "unexpected file in src"
wanted="Cargo.toml LICENSE $(find src -type f -name '*.rs' | sort) models/$VAD.gz"
for name in $MODELS; do wanted="$wanted models/$name.tzf.gz"; done
for path in $wanted; do
  [ -f "$path" ] || fail "missing $path"
  if [ "$PINNED" = 1 ]; then
    expected=$(printf '%s\n' "$SHA256S" | awk -v p="$path" '$2 == p {print $1}')
    [ -n "$expected" ] || fail "no checksum for $path"
    [ "$(sha256sum "$path" | awk '{print $1}')" = "$expected" ] || fail "checksum of $path"
  fi
done
if grep -Eq '^[[:space:]]*(build|links|proc-macro)[[:space:]]*=|^[[:space:]]*\[(build-dependencies|dev-dependencies|workspace|patch|replace|target|dependencies\.)|^[[:space:]]*dependencies\.' Cargo.toml; then fail "Cargo.toml has a build script or extra sections"; fi
deps=$(awk '/^\[/{inside = ($0 ~ /^\[dependencies\]/)} inside && !/^\[/ && !/^[[:space:]]*(#|$)/' Cargo.toml)
[ -z "$deps" ] || fail "tinyasr has dependencies now"

report "plugin tinyasr: building"
rm -rf "$STAGE/tree"
mkdir -p "$STAGE/tree/tinyasr" "$STAGE/tree/models" "$STAGE/home" "$STAGE/target" || fail "build folder"
cp Cargo.toml "$STAGE/tree/tinyasr/" && cp -R src "$STAGE/tree/tinyasr/" && cp LICENSE "$STAGE/tree/" || fail "copy source"
gzip -dc "models/$VAD.gz" > "$STAGE/tree/models/$VAD" || fail "unpack models"
for name in $MODELS; do gzip -dc "models/$name.tzf.gz" > "$STAGE/tree/models/$name.tzf" || fail "unpack models"; done
cp -R "$SOURCES/service" "$STAGE/tree/service" || fail "service source"
sed -i 's#path = "../repo"#path = "../tinyasr"#' "$STAGE/tree/service/Cargo.toml"
chown -R nobody:nogroup "$STAGE/tree" "$STAGE/home" "$STAGE/target" || fail "build folder owner"
build() { runuser -u nobody -- env HOME="$STAGE/home" CARGO_HOME="$STAGE/home/cargo" CARGO_NET_OFFLINE=true cargo "$@" --manifest-path "$STAGE/tree/service/Cargo.toml"; }
build generate-lockfile --offline >>"$LOG" 2>&1 || fail "lock file"
lock="$STAGE/tree/service/Cargo.lock"
[ "$(grep -c '^\[\[package\]\]' "$lock")" = 2 ] && ! grep -Eq '^(source|checksum) = ' "$lock" || fail "the build wants extra packages"
build build --release --offline --locked --target-dir "$STAGE/target" >>"$LOG" 2>&1 || fail "this version didn't build"
mkdir -p "$STAGE/tree/bin" && cp "$STAGE/target/release/tinyasr-service" "$STAGE/tree/bin/" || fail "binary"
printf 'TINYASR_COMMIT=%s\n' "$COMMIT" > "$STAGE/tree/env"
( cd "$STAGE/fetch" && sha256sum $wanted ) > "$STAGE/tree/SHA256SUMS"
rm -rf "$STAGE/tree/service/target"
chown -R root:root "$STAGE/tree" && chmod -R a+rX,go-w "$STAGE/tree" || fail "permissions"

report "plugin tinyasr: testing the new build"
NEW="$STAGE/tree"
answer=$(runuser -u nobody -- "$NEW/bin/tinyasr-service" --check --models "$NEW/models" --commit "$COMMIT" 2>>"$LOG") || fail "the new build failed its model check"
case "$answer" in *'"ok":true'*) ;; *) fail "the new build failed its model check" ;; esac
for name in $MODELS; do case "$answer" in *"\"$name\""*) ;; *) fail "model $name did not load" ;; esac; done
runuser -u nobody -- "$NEW/bin/tinyasr-service" --port "$SMOKE_PORT" --models "$NEW/models" --commit "$COMMIT" >>"$LOG" 2>&1 &
smoke=$!
ok=0
for attempt in $(seq 1 50); do
  if answer=$(printf '{"op":"info"}\n' | socat -t 5 - "TCP:127.0.0.1:$SMOKE_PORT" 2>/dev/null); then
    case "$answer" in *'"ok":true'*"\"commit\":\"$COMMIT\""*) ok=1; break ;; esac
  fi
  sleep 0.2
done
first=${MODELS%% *}
lang=${first%%-*}
if [ "$ok" = 1 ]; then
  answer=$( { printf '{"op":"transcribe","lang":"%s"}\n' "$lang"; head -c 128000 /dev/zero; printf '\255\336\300\177'; } | socat -t 20 - "TCP:127.0.0.1:$SMOKE_PORT" 2>/dev/null | tail -n 1)
  case "$answer" in '{"final":'*) ;; *) ok=0 ;; esac
fi
kill "$smoke" 2>/dev/null; wait "$smoke" 2>/dev/null
[ "$ok" = 1 ] || fail "the new build did not answer on its socket"

report "plugin tinyasr: switching to $COMMIT"
old=$(readlink "$ROOT/current" 2>/dev/null || true)
[ "${old:-}" = "builds/$COMMIT" ] && systemctl stop harness-tinyasr.service 2>/dev/null
rm -rf "$BUILD"
mv "$STAGE/tree" "$BUILD" || fail "move the build"
cat > /etc/systemd/system/harness-tinyasr.service <<HARNESS_UNIT
[Unit]
Description=Agent harness tinyasr dictation service
StartLimitIntervalSec=300
StartLimitBurst=5
[Service]
User=nobody
EnvironmentFile=$ROOT/current/env
ExecStart=$ROOT/current/bin/tinyasr-service --port $PORT --models $ROOT/current/models --commit \${TINYASR_COMMIT}
MemoryMax=$MEMORY_MAX
Restart=on-failure
RestartSec=2
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
IPAddressDeny=any
IPAddressAllow=localhost
[Install]
WantedBy=multi-user.target
HARNESS_UNIT
cat > /etc/systemd/system/harness-tinyasr-listener.service <<HARNESS_UNIT
[Unit]
Description=Expose tinyasr to the host over vsock
[Service]
ExecStartPre=-/sbin/modprobe vmw_vsock_virtio_transport
ExecStart=/usr/bin/socat -t 30 VSOCK-LISTEN:$PORT,reuseaddr,fork TCP:127.0.0.1:$PORT
Restart=always
RestartSec=1
[Install]
WantedBy=multi-user.target
HARNESS_UNIT
[ -n "${old:-}" ] && [ "$old" != "builds/$COMMIT" ] && ln -sfn "$old" "$ROOT/previous"
ln -sfn "builds/$COMMIT" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current" || fail "switch"
systemctl daemon-reload
systemctl enable harness-tinyasr.service harness-tinyasr-listener.service >>"$LOG" 2>&1 || fail "enable services"
systemctl restart harness-tinyasr.service harness-tinyasr-listener.service >>"$LOG" 2>&1
ready=0
for attempt in $(seq 1 30); do
  answer=$(printf '{"op":"info"}\n' | socat -t 5 - "TCP:127.0.0.1:$PORT" 2>/dev/null)
  case "$answer" in *"\"commit\":\"$COMMIT\""*) ready=1; break ;; esac
  sleep 1
done
if [ "$ready" != 1 ]; then
  journalctl -u harness-tinyasr.service -n 30 --no-pager >>"$LOG"
  if [ -n "${old:-}" ] && [ "$old" != "builds/$COMMIT" ]; then
    ln -sfn "$old" "$ROOT/current.new" && mv -T "$ROOT/current.new" "$ROOT/current"
    systemctl restart harness-tinyasr.service >>"$LOG" 2>&1
    fail "the new build did not start; went back to ${old#builds/}"
  fi
  fail "tinyasr service did not start"
fi
keep="builds/$COMMIT"
previous=$(readlink "$ROOT/previous" 2>/dev/null || true)
for folder in "$ROOT"/builds/*; do
  case "builds/${folder##*/}" in "$keep"|"${previous:-none}") ;; *) rm -rf "$folder" ;; esac
done
rm -rf "$STAGE"
report "plugin tinyasr: dictation service ready at $COMMIT"
