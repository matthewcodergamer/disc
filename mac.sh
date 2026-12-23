#!/bin/bash
# Sets this Mac up to download for Snag over your home internet.
# To remove it: curl -fsSL __SITE__/mac | bash -s remove
set -euo pipefail

# Wrapped so that nothing below can swallow the rest of the script when it is piped in.
main() {
SITE="__SITE__"
APP="$HOME/Snag"
NAME="com.snag.home"
PLIST="$HOME/Library/LaunchAgents/$NAME.plist"

if [ "${1:-}" = remove ]; then
  launchctl bootout "gui/$(id -u)/$NAME" 2>/dev/null || true
  rm -f "$PLIST"
  if [ -f "$APP/home.py" ]; then rm -rf "$APP"; fi
  echo "Snag is off this Mac."
  exit 0
fi

mkdir -p "$APP/bin" "$(dirname "$PLIST")"
cd "$APP"
echo "Getting Snag. The first time takes a few minutes."
curl -fsSL "https://codeload.github.com/matthewcodergamer/disc/tar.gz/refs/heads/snag" | tar xzf - --strip-components 1

if [ ! -x bin/uv ]; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$APP/bin" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1
fi
[ -d venv ] || bin/uv venv -q --python 3.13 venv
bin/uv pip install -q --python venv/bin/python --upgrade -r requirements.txt imageio-ffmpeg qrcode playwright
ln -sf "$(venv/bin/python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" venv/bin/ffmpeg
echo "Getting the browser that finds embedded videos."
venv/bin/python -m playwright install --only-shell chromium >browser.log 2>&1 || echo "The browser didn't install. Everything else still works."

if [ ! -x bin/cloudflared ]; then
  case "$(uname -m)" in arm64) chip=arm64 ;; *) chip=amd64 ;; esac
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-$chip.tgz" | tar xzf - -C bin
fi

[ -s key ] || (umask 077; venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(24))' > key)
key=$(cat key)

# Start now, and again whenever you log in. caffeinate keeps the Mac awake while it's plugged in.
cat > "$PLIST" <<XML
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$NAME</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/caffeinate</string><string>-s</string>
    <string>$APP/venv/bin/python</string><string>$APP/home.py</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>SNAG_SITE</key><string>$SITE</string>
    <key>PATH</key><string>$APP/venv/bin:/usr/bin:/bin:/usr/sbin:/sbin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$APP/log.txt</string>
  <key>StandardErrorPath</key><string>$APP/log.txt</string>
</dict></plist>
XML
launchctl bootout "gui/$(id -u)/$NAME" 2>/dev/null || true
sleep 2
launchctl bootstrap "gui/$(id -u)" "$PLIST"

echo "Connecting this Mac to $SITE"
ready=""
for _ in $(seq 60); do
  if curl -fsS -m 60 -H "X-Snag-Key: $key" "$SITE/api/home" 2>/dev/null | grep -q '"url":"http'; then ready=1; break; fi
  sleep 3
done
if [ -z "$ready" ]; then
  echo "This Mac isn't connected yet. The last lines of its log:"
  tail -15 log.txt 2>/dev/null || true
  exit 1
fi

venv/bin/python -c "import qrcode,sys; q=qrcode.QRCode(border=2); q.add_data(sys.argv[1]); q.print_ascii(invert=True)" "$SITE/#pair=$key"
echo "Point your iPhone's camera at the code. That's the last step."
echo "You can close this window. Snag keeps running whenever this Mac is on."
}
main "$@" </dev/null
