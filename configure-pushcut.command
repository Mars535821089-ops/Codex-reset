#!/bin/zsh
set -eu

NOTIFIER="/Users/mars/Library/Application Support/CodexResetNotifier/codex_reset_notifier.py"
/usr/bin/python3 "$NOTIFIER" --configure-pushcut
/usr/bin/osascript -e 'display notification "Webhook 已安全存入钥匙串" with title "Codex Reset Notifier"'
