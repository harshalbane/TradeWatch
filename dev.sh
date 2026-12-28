#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"
root="$PWD"

for command in uv dotnet node curl lsof; do
  if ! command -v "$command" >/dev/null; then
    printf 'Required command not found: %s\n' "$command" >&2
    exit 1
  fi
done

for port in 8000 5080 5173; do
  if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null; then
    printf 'Port %s is already in use. Stop the existing service before running this script.\n' "$port" >&2
    lsof -nP -iTCP:"$port" -sTCP:LISTEN >&2
    exit 1
  fi
done

vite="$root/web_app/node_modules/vite/bin/vite.js"
if [[ ! -f "$vite" ]]; then
  printf 'Frontend dependencies are missing. Run (cd web_app && npm ci) first.\n' >&2
  exit 1
fi

dotnet build service_tier --nologo -p:UseAppHost=false

pids=()
names=()
cleanup() {
  for pid in "${pids[@]}"; do
    if kill -0 "$pid" 2>/dev/null; then
      kill -TERM "$pid" 2>/dev/null || true
    fi
  done
  wait
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

start() {
  local name="$1"
  shift
  "$@" &
  pids+=("$!")
  names+=("$name")
}

check_running() {
  local i status
  for i in "${!pids[@]}"; do
    if ! kill -0 "${pids[$i]}" 2>/dev/null; then
      status=0
      wait "${pids[$i]}" || status=$?
      printf '%s stopped (exit %s); shutting down the dev stack.\n' "${names[$i]}" "$status" >&2
      exit 1
    fi
  done
}

wait_for_http() {
  local url="$1" deadline=$((SECONDS + 45))
  until curl -fsS --max-time 1 "$url" >/dev/null 2>&1; do
    check_running
    if (( SECONDS >= deadline )); then
      printf 'Timed out waiting for %s.\n' "$url" >&2
      exit 1
    fi
    sleep 0.25
  done
  check_running
}

start Python uv run --no-project --python 3.13 --with-requirements data_service/requirements.txt \
  python -m uvicorn data_service.main:app --host 127.0.0.1 --port 8000
wait_for_http http://127.0.0.1:8000/health

# Development mode loads .NET User Secrets, where the optional AI settings live.
start C# env ASPNETCORE_ENVIRONMENT=Development DataService__BaseUrl=http://127.0.0.1:8000 \
  dotnet service_tier/bin/Debug/net10.0/TradeWatch.Service.dll --urls http://127.0.0.1:5080
wait_for_http http://127.0.0.1:5080/health

start Vite node "$vite" "$root/web_app" --host 127.0.0.1 --port 5173
wait_for_http http://127.0.0.1:5173/api/health

printf '\nTradeWatch is ready at http://localhost:5173 (Ctrl+C stops all three services).\n'
while true; do
  sleep 1
  check_running
done
