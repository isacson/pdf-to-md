#!/usr/bin/env bash
# Setup script for the PDF → Markdown auto-converter.
# Run once: bash setup.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV="$HOME/.venvs/pdf-to-md"
PYTHON="$VENV/bin/python3"
PLIST_LABEL="com.adam.pdf-to-md"
PLIST_PATH="$HOME/Library/LaunchAgents/$PLIST_LABEL.plist"

echo "==> Installing Homebrew dependencies…"

if ! command -v tesseract &>/dev/null; then
    echo "    Installing tesseract (OCR engine)…"
    brew install tesseract
else
    echo "    tesseract already installed."
fi

if ! command -v pdftoppm &>/dev/null; then
    echo "    Installing poppler (required by pdf2image)…"
    brew install poppler
else
    echo "    poppler already installed."
fi

echo "==> Creating/updating Python virtual environment via uv…"
UV_PROJECT_ENVIRONMENT="$VENV" uv sync --project "$SCRIPT_DIR"

echo "==> Creating LaunchAgent…"
mkdir -p "$HOME/Library/LaunchAgents"

cat > "$PLIST_PATH" << EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>$PLIST_LABEL</string>
    <key>ProgramArguments</key>
    <array>
        <string>$PYTHON</string>
        <string>$SCRIPT_DIR/convert.py</string>
    </array>
    <key>WatchPaths</key>
    <array>
        <string>$SCRIPT_DIR</string>
    </array>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
    </dict>
    <key>StandardOutPath</key>
    <string>$SCRIPT_DIR/convert.log</string>
    <key>StandardErrorPath</key>
    <string>$SCRIPT_DIR/convert.log</string>
</dict>
</plist>
EOF

echo "==> Loading LaunchAgent…"
# Unload first in case it was previously registered
launchctl unload "$PLIST_PATH" 2>/dev/null || true
launchctl load "$PLIST_PATH"

echo ""
echo "All done!"
echo ""
echo "  Watched folder : $SCRIPT_DIR"
echo "  Python venv    : $VENV"
echo "  LaunchAgent    : $PLIST_PATH"
echo "  Log file       : $SCRIPT_DIR/convert.log"
echo ""
echo "Drop any PDF into the folder — it will be converted to Markdown"
echo "and opened automatically in BBEdit."
echo ""
echo "To stop the watcher:  launchctl unload $PLIST_PATH"
echo "To restart it:        launchctl load   $PLIST_PATH"
