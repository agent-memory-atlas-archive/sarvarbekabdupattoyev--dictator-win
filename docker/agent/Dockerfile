# Dictator agent image: Hermes Agent (+ opencode) in Debian 13, the container counterpart of the macOS
# VM provisioning (GuestScripts.userData + harness-provision). See docs/study/01-vm-guest.md §1, §5 and
# docs/study/08-hermes-agent.md §8.
#
#   docker build -t dictator-agent:base docker/agent
#
# Runtime config is NOT baked in: on every start, harness-init fetches /harness/bootstrap.sh from the
# host proxy (through the relay socket) exactly like the VM's hermes-gateway.service did.
FROM debian:trixie-slim

ARG HERMES_TAG=v0.22.7
ARG HERMES_COMMIT=b200f5bc60e31588ba2cb60e288029c4a54ba5fa
ARG HERMES_CHANNEL=stable
ARG WITH_OPENCODE=1

ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8 LC_ALL=C.UTF-8

# apt tuning as in the VM (99harness): IPv4, retries, timeouts, no translations.
RUN printf 'Acquire::ForceIPv4 "true";\nAcquire::Retries "5";\nAcquire::http::Timeout "30";\nAcquire::https::Timeout "30";\nAcquire::Languages "none";\n' \
        > /etc/apt/apt.conf.d/99harness

# Optional: a corporate/antivirus TLS root CA (the build machine intercepts TLS). Put .crt files in
# docker/agent/certs/ and they are trusted by apt, curl, git, pip and uv.
COPY certs/ /usr/local/share/ca-certificates/dictator/
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && \
    update-ca-certificates && rm -rf /var/lib/apt/lists/*
ENV SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    NODE_EXTRA_CA_CERTS=/etc/ssl/certs/ca-certificates.crt UV_NATIVE_TLS=1

# GuestScripts.firstPackages + laterPackages, plus what the slim image lacks (python3, procps, iproute2)
# and what replaces systemd/vsock (tini, socat, util-linux for setpriv).
RUN for i in 1 2 3; do apt-get update && apt-get install -y --no-install-recommends \
        curl git libatomic1 xz-utils unzip build-essential python3 python3-venv procps iproute2 \
        socat tini util-linux nftables iptables jq less file && break; sleep 10; done && \
    rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash -c "Hermes Agent" hermes && passwd -l hermes >/dev/null && \
    mkdir -p /run/harness /var/lib/harness/addons /var/lib/harness/defaults && \
    install -d -o hermes -g hermes /home/hermes/.harness /home/hermes/work /home/hermes/downloads \
        /home/hermes/uploads /home/hermes/images /home/hermes/previews /home/hermes/widgets /home/hermes/mac-files

USER hermes
WORKDIR /home/hermes
ENV HOME=/home/hermes PATH=/home/hermes/.local/bin:/home/hermes/.opencode/bin:/usr/local/bin:/usr/bin:/bin

# Hermes, with the exact installer and flags Dictator uses in the VM (3 tries: flaky TLS on some networks).
RUN set -eu; ok=0; for i in 1 2 3; do \
      if curl -fsSL --connect-timeout 20 --max-time 180 --retry 3 --retry-delay 5 \
           "https://raw.githubusercontent.com/NousResearch/hermes-agent/${HERMES_TAG}/scripts/install.sh" -o /tmp/hi.sh && \
         bash /tmp/hi.sh --non-interactive --skip-browser --skip-computer-use --channel "${HERMES_CHANNEL}" \
           ${HERMES_COMMIT:+--commit ${HERMES_COMMIT}}; then ok=1; break; fi; \
      echo "hermes install attempt $i failed" >&2; sleep 15; done; \
    [ "$ok" = 1 ]; rm -f /tmp/hi.sh; \
    if [ ! -x "$HOME/.local/bin/hermes" ]; then \
      launcher="$(find "$HOME/.hermes" -maxdepth 5 -path '*/.hermes/bin/hermes' -type f -executable | head -n 1)"; \
      mkdir -p "$HOME/.local/bin"; ln -sf "$launcher" "$HOME/.local/bin/hermes"; fi; \
    hermes --version

# opencode (upstream installs it unpinned too).
RUN if [ "$WITH_OPENCODE" = 1 ]; then \
      for i in 1 2 3; do curl -fsSL https://opencode.ai/install | bash -s -- --no-modify-path && break; sleep 10; done; \
      "$HOME/.opencode/bin/opencode" --version || true; fi

# API server warm-up: the first `gateway run` installs the server's Python deps. Stop it by PID
# (pkill -f would match this RUN's own shell).
RUN set -eu; \
    hermes config set API_SERVER_KEY build-warmup-0123456789abcdef >/dev/null; \
    timeout 120 hermes gateway run >/tmp/warmup.log 2>&1 & gw=$!; \
    ok=0; for i in $(seq 1 200); do \
      if curl -fsS --max-time 2 http://127.0.0.1:8642/health >/dev/null 2>&1; then ok=1; break; fi; sleep 0.5; done; \
    kill -INT "$gw" 2>/dev/null || true; wait "$gw" 2>/dev/null || true; \
    tail -n 15 /tmp/warmup.log; rm -f /tmp/warmup.log; \
    hermes config unset API_SERVER_KEY >/dev/null 2>&1 || true; \
    [ "$ok" = 1 ] || { echo "api server warm-up failed" >&2; exit 1; }

USER root
# Hermes' installer verified uv; root's plugin installs reuse it instead of bootstrapping uv with pip.
RUN uv_bin="$(find /home/hermes/.local/bin /home/hermes/.hermes -maxdepth 4 -name uv -type f -perm -u+x | head -n1)"; \
    [ -n "$uv_bin" ] && install -m 0755 "$uv_bin" /usr/local/bin/uv || true; \
    ln -sf "$(command -v python3)" /usr/local/bin/python; \
    [ -x /home/hermes/.opencode/bin/opencode ] && ln -sf /home/hermes/.opencode/bin/opencode /usr/local/bin/opencode || true

COPY harness-init harness-log /usr/local/bin/
RUN chmod 0755 /usr/local/bin/harness-init /usr/local/bin/harness-log && \
    sed -i 's/\r$//' /usr/local/bin/harness-init /usr/local/bin/harness-log

LABEL dictator.imageVersion="2" dictator.hermes="${HERMES_TAG}" dictator.hermesCommit="${HERMES_COMMIT}"

# PID 1 is tini; harness-init (root) sets up the sockets, runs the host's maintenance script, then
# supervises the gateway as the hermes user.
ENTRYPOINT ["/usr/bin/tini", "-g", "--", "/usr/local/bin/harness-init"]
