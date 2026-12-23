#!/bin/bash
# Runs Snag on this Mac and prints a link to open on a phone.
set -euo pipefail
REPO="matthewcodergamer/disc"
APP="$HOME/Snag"
mkdir -p "$APP/bin"
cd "$APP"

echo "Getting Snag..."
curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/snag" | tar xz --strip-components 1

if [ ! -x bin/uv ]; then
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$APP/bin" UV_NO_MODIFY_PATH=1 sh >/dev/null 2>&1
fi
[ -d venv ] || bin/uv venv -q --python 3.13 venv
bin/uv pip install -q --python venv/bin/python --upgrade -r requirements.txt imageio-ffmpeg qrcode
ln -sf "$(venv/bin/python -c 'import imageio_ffmpeg; print(imageio_ffmpeg.get_ffmpeg_exe())')" venv/bin/ffmpeg

if [ ! -x bin/cloudflared ]; then
  case "$(uname -m)" in arm64) chip=arm64 ;; *) chip=amd64 ;; esac
  curl -fsSL "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-darwin-$chip.tgz" | tar xz -C bin
fi

export PATH="$APP/venv/bin:$PATH" PORT=8700 SNAG_CONVERT=1
venv/bin/python app.py &
server=$!
bin/cloudflared tunnel --no-autoupdate --url "http://127.0.0.1:$PORT" >tunnel.log 2>&1 &
tunnel=$!
trap 'kill $server $tunnel 2>/dev/null || true' EXIT
command -v caffeinate >/dev/null && caffeinate -i -w $server &

link=""
for _ in $(seq 60); do
  link=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' tunnel.log | head -1 || true)
  [ -n "$link" ] && break
  sleep 1
done
if [ -z "$link" ]; then echo "The link didn't open. Check this Mac's internet connection and run this again."; exit 1; fi

venv/bin/python -c "import qrcode,sys; q=qrcode.QRCode(border=2); q.add_data(sys.argv[1]); q.print_ascii(invert=True)" "$link"
echo "Point your iPhone's camera at the code, or open: $link"
echo "Keep this window open. Close it to stop."
wait $server
