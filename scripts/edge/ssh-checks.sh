#!/bin/bash
# Run the SSH helper checks on the isolated Windows VM. Optional ORBIT_PWSH_ZIP
# points at a verified Windows x64 portable PowerShell ZIP when PS7 is absent.
# Pass --live to also verify a Terminal connection to a temporary loopback
# endpoint. ORBIT_ENDPOINT_PYTHON must provide Paramiko (default: python3).
set -euo pipefail
source "$(dirname "$0")/env.sh"
cd "$REPO"
live=false
case "${1:-}" in
  --live) live=true ;;
  "") ;;
  *) echo "Usage: $0 [--live]" >&2; exit 2 ;;
esac
remote="orbit-ssh-check-$(date +%s)-$$"
stage=$(mktemp -d /tmp/orbit-ssh-check.XXXXXXXX)
endpoint_pid=
tunnel_pid=
local_endpoint=
finish() {
  local status=$?
  if [ -n "$tunnel_pid" ]; then kill "$tunnel_pid" 2>/dev/null || true; fi
  if [ -n "$endpoint_pid" ]; then kill "$endpoint_pid" 2>/dev/null || true; fi
  if ! vm "powershell -NoProfile -NonInteractive -Command \"if (Test-Path -LiteralPath '$remote') { Remove-Item -ErrorAction Stop -Recurse -Force -LiteralPath '$remote' }\""; then
    echo "Could not remove the Windows SSH fixture folder $remote" >&2
    status=1
  fi
  rm -rf -- "$stage"
  if [ -n "$local_endpoint" ]; then rm -rf -- "$local_endpoint"; fi
  exit "$status"
}
trap finish EXIT
cp windows/{Install-OrbitSsh,OrbitSshLauncher,Uninstall-OrbitSsh}.ps1 "$stage/"
cp scripts/edge/ssh-checks.ps1 tests/fixtures/ssh.json "$stage/"
if [ -n "${ORBIT_PWSH_ZIP:-}" ]; then cp "$ORBIT_PWSH_ZIP" "$stage/pwsh.zip"; fi
if "$live"; then
  local_endpoint=$(mktemp -d /tmp/orbit-ssh-endpoint.XXXXXXXX)
  "${ORBIT_ENDPOINT_PYTHON:-python3}" scripts/edge/ssh-endpoint.py "$local_endpoint" > "$local_endpoint/endpoint.log" 2>&1 &
  endpoint_pid=$!
  for _ in $(seq 1 50); do
    [ -s "$local_endpoint/live-port" ] && break
    kill -0 "$endpoint_pid" 2>/dev/null || { cat "$local_endpoint/endpoint.log"; exit 1; }
    sleep 0.2
  done
  port=$(cat "$local_endpoint/live-port")
  mv "$local_endpoint/"{live-port,test-host-key,test-identity} "$stage/"
  ssh "${SSH_OPTS[@]}" -o ExitOnForwardFailure=yes -N -R "127.0.0.1:$port:127.0.0.1:$port" "$VM" > "$local_endpoint/tunnel.log" 2>&1 &
  tunnel_pid=$!
fi
to_vm -r "$stage" "$remote"
vm "powershell -NoProfile -ExecutionPolicy Bypass -File $remote\\ssh-checks.ps1"
if "$live"; then
  for _ in $(seq 1 30); do
    kill -0 "$endpoint_pid" 2>/dev/null || break
    sleep 0.2
  done
  cat "$local_endpoint/endpoint.log"
  grep -q '^PASS SSH19' "$local_endpoint/endpoint.log"
  wait "$endpoint_pid"
fi
