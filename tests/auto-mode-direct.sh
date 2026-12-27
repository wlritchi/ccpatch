#!/usr/bin/env bash
# Linux only. Give the real default API origin to the mock, with no route out.
set -eu
: "${CCPATCH_STOCK_CLAUDE:?set to the absolute stock wrapper path}"
exec unshare --user --map-root-user --net --mount --propagation private bash -seu -- "$@" <<'ISOLATED'
ip link set lo up
dir=$(mktemp -d)
trap 'rm -f "$dir"/{hosts,nsswitch,cert,key}; rmdir "$dir"' EXIT
printf '127.0.0.1 localhost api.anthropic.com\n' > "$dir/hosts"
# systemd-resolved on the host could otherwise answer before the hosts file.
sed 's/^hosts:.*/hosts: files/' /etc/nsswitch.conf > "$dir/nsswitch"
mount --bind "$dir/hosts" /etc/hosts
mount --bind "$dir/nsswitch" /etc/nsswitch.conf
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -days 1 -nodes \
    -subj /CN=api.anthropic.com -addext subjectAltName=DNS:api.anthropic.com \
    -keyout "$dir/key" -out "$dir/cert"
CCPATCH_TEST_API_TLS="$dir" .venv/bin/python -m pytest tests/ccpatch/test_auto_mode_host.py "$@"
ISOLATED
