#!/bin/sh
cd "$(dirname "$0")" || exit 1
PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
export PATH
while ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; do
    echo 'Azeroth Chronicle needs Python 3.9 or newer. Press Return to open the official installer, or Ctrl-C to exit.'
    read -r answer || exit 1
    open https://www.python.org/downloads/macos/
    echo 'Once Python is installed, press Return to check again.'
    read -r answer || exit 1
done
python3 -B companion/setup_launcher.py || { echo 'Press Return to close.'; read -r answer; exit 1; }
