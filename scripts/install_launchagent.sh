#!/usr/bin/env bash
set -euo pipefail

# Install video-review-tool as a persistent macOS LaunchAgent (auto-starts at login)
# Usage:
#   ./scripts/install_launchagent.sh --root /path/to/projects [--port 8765]
#   ./scripts/install_launchagent.sh --config /path/to/config.json

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PYTHON_BIN="$(command -v python3)"
LABEL="com.user.video-review-tool"
PLIST_PATH="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_OUT="/tmp/video-review-tool.log"
LOG_ERR="/tmp/video-review-tool.err"

CONFIG_PATH=""
ROOT_PATH=""
PORT="8765"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --config) CONFIG_PATH="$2"; shift 2 ;;
    --root) ROOT_PATH="$2"; shift 2 ;;
    --port) PORT="$2"; shift 2 ;;
    --label) LABEL="$2"; PLIST_PATH="$HOME/Library/LaunchAgents/${LABEL}.plist"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--config /path/to/config.json] [--root /path/to/projects] [--port 8765] [--label com.user.video-review-tool]"
      exit 0
      ;;
    *) echo "Unknown argument: $1" >&2; exit 1 ;;
  esac
done

ARGS_XML="        <string>${PYTHON_BIN}</string>
        <string>${REPO_DIR}/review_server.py</string>"

if [[ -n "$CONFIG_PATH" ]]; then
  ARGS_XML="${ARGS_XML}
        <string>--config</string>
        <string>${CONFIG_PATH}</string>"
elif [[ -n "$ROOT_PATH" ]]; then
  ARGS_XML="${ARGS_XML}
        <string>--root</string>
        <string>${ROOT_PATH}</string>
        <string>--port</string>
        <string>${PORT}</string>"
else
  echo "Error: provide either --config <path> or --root <projects_dir>" >&2
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST_PATH" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>${LABEL}</string>
    <key>ProgramArguments</key>
    <array>
${ARGS_XML}
    </array>
    <key>WorkingDirectory</key>
    <string>${REPO_DIR}</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
        <key>PYTHONUNBUFFERED</key>
        <string>1</string>
    </dict>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>${LOG_OUT}</string>
    <key>StandardErrorPath</key>
    <string>${LOG_ERR}</string>
</dict>
</plist>
EOF

UID_NUM="$(id -u)"
launchctl bootout "gui/${UID_NUM}/${LABEL}" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "$PLIST_PATH"
launchctl kickstart -k "gui/${UID_NUM}/${LABEL}"

echo "Installed and started ${LABEL} -> ${PLIST_PATH}"
echo "Logs: ${LOG_OUT} / ${LOG_ERR}"
