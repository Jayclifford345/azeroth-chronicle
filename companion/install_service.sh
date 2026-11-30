#!/bin/sh
# Start the Azeroth Chronicle journal at login on macOS, and restart it if it stops.
#   companion/install_service.sh [--client PATH] [--runtime PATH] [--port N]
#   companion/install_service.sh --status
#   companion/install_service.sh --uninstall
set -eu
label=com.azeroth-chronicle.companion
plist="$HOME/Library/LaunchAgents/$label.plist"
client="/Volumes/T7/Blizzard/World of Warcraft/_forever_"
runtime="$HOME/Library/Application Support/Azeroth Chronicle"
port=8096
next_login=false
export_dir=
cloud_env=
domain="gui/$(id -u)"

usage() {
    sed -n '2,5s/^# \{0,1\}//p' "$0" >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case $1 in
        --next-login) next_login=true; shift ;;
        --export-dir) [ $# -ge 2 ] || usage; export_dir=$2; shift 2 ;;
        --cloud-env) [ $# -ge 2 ] || usage; cloud_env=$2; shift 2 ;;
        --client) [ $# -ge 2 ] || usage; client=$2; shift 2 ;;
        --runtime) [ $# -ge 2 ] || usage; runtime=$2; shift 2 ;;
        --port) [ $# -ge 2 ] || usage; port=$2; shift 2 ;;
        --status)
            if [ ! -f "$plist" ]; then echo "Not installed."; exit 1; fi
            if info=$(launchctl print "$domain/$label" 2>/dev/null); then
                printf '%s\n' "$info" | grep -E '^[[:space:]]*(state|pid|runs|last exit code) = ' | sed 's/^[[:space:]]*//'
                echo "Journal: http://127.0.0.1:$(plutil -extract ProgramArguments.8 raw "$plist" 2>/dev/null || echo "$port")"
            else
                echo "Installed at $plist but not loaded. Log out and in, or run this installer again."
                exit 1
            fi
            exit 0 ;;
        --uninstall)
            launchctl bootout "$domain/$label" 2>/dev/null || true
            rm -f "$plist"
            echo "Removed the login item. Your exports and settings are unchanged."
            exit 0 ;;
        *) usage ;;
    esac
done

if [ "$(uname -s)" != Darwin ]; then
    echo "This installer uses launchd and runs on macOS only." >&2
    exit 1
fi
case $port in ''|*[!0-9]*) echo "Port must be a number." >&2; exit 2 ;; esac
command -v python3 >/dev/null || { echo "python3 not found on PATH." >&2; exit 1; }
# Record the interpreter itself, not a version-manager shim that needs a login shell.
python=${CHRONICLE_PYTHON:-$(python3 -c 'import sys; print(sys.executable)')}
companion=$(cd "$(dirname "$0")" && pwd)

# Escape the five XML special characters for values placed in the property list.
xml() {
    printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' -e 's/"/\&quot;/g' -e "s/'/\&apos;/g"
}

mkdir -p -m 700 "$runtime" "$HOME/Library/LaunchAgents"
tmp=$(mktemp "$plist.XXXXXX")
trap 'rm -f "$tmp"' EXIT
cat >"$tmp" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>$(xml "$python")</string>
    <string>-B</string>
    <string>$(xml "$companion/watch_recordings.py")</string>
    <string>--client</string><string>$(xml "$client")</string>
    <string>--export-dir</string><string>$(xml "${export_dir:-$runtime/exports}")</string>
    <string>--port</string><string>$port</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>AZEROTH_CHRONICLE_CLOUD_ENV</key><string>$(xml "${cloud_env:-$runtime/cloud.env}")</string>
    <key>PATH</key><string>$(xml "$PATH")</string>
  </dict>
  <key>WorkingDirectory</key><string>$(xml "$companion")</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>30</integer>
  <key>StandardOutPath</key><string>$(xml "$runtime/companion.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$runtime/companion.log")</string>
</dict>
</plist>
EOF
plutil -lint "$tmp" >/dev/null
chmod 600 "$tmp"
if [ "$next_login" = false ]; then launchctl bootout "$domain/$label" 2>/dev/null || true; fi
mv "$tmp" "$plist"
trap - EXIT
if [ "$next_login" = false ]; then launchctl bootstrap "$domain" "$plist"; fi
echo "The journal now starts at login: http://127.0.0.1:$port"
echo "Log: $runtime/companion.log"
