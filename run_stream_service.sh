#!/usr/bin/env bash
set -euo pipefail

BASE="$(cd "$(dirname "$0")/HCNetSDK" && pwd)"
export LD_LIBRARY_PATH="$BASE/lib/linux:$BASE/lib:$BASE/lib/HCNetSDKCom:${LD_LIBRARY_PATH:-}"

exec python3 "$(cd "$(dirname "$0")" && pwd)/stream_app.py"


