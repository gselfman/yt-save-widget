#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC_HOST_DIR="$ROOT/native-host"
EXT_DIR="$ROOT/extension"
INSTALL_DIR="$HOME/Library/Application Support/YTSaveWidget"
HOST_NAME="com.ytsave.widget"
EXT_ID="$(tr -d '[:space:]' < "$SRC_HOST_DIR/extension_id.txt")"
PYTHON_BIN="${PYTHON_BIN:-/usr/local/bin/python3}"
if [ ! -x "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3)"
fi

echo "Проект: $ROOT"
echo "ID расширения: $EXT_ID"
echo "Каталог помощника: $INSTALL_DIR"

if [ ! -x /opt/homebrew/bin/ffmpeg ] && ! command -v ffmpeg >/dev/null 2>&1; then
  echo "FFmpeg не найден. Установите его и повторите: brew install ffmpeg"
  exit 1
fi

NODE_BIN="$(command -v node || true)"
DENO_BIN="$(command -v deno || true)"
if [ -z "$NODE_BIN" ] && [ -z "$DENO_BIN" ]; then
  echo "Нужен Node.js или Deno. Установите Node.js и повторите."
  exit 1
fi

mkdir -p "$INSTALL_DIR"
cp "$SRC_HOST_DIR/host.py" "$INSTALL_DIR/host.py"
chmod +x "$INSTALL_DIR/host.py"

if [ ! -x "$INSTALL_DIR/.venv/bin/python3" ]; then
  echo "Создаю виртуальное окружение Python…"
  "$PYTHON_BIN" -m venv "$INSTALL_DIR/.venv"
fi
"$INSTALL_DIR/.venv/bin/pip" install -U "yt-dlp[default]" >/dev/null

NODE_DIR=""
if [ -n "$NODE_BIN" ]; then
  NODE_DIR="$(cd "$(dirname "$NODE_BIN")" && pwd)"
fi
DENO_DIR=""
if [ -n "$DENO_BIN" ]; then
  DENO_DIR="$(cd "$(dirname "$DENO_BIN")" && pwd)"
fi
FFMPEG_BIN="$(command -v ffmpeg || echo /opt/homebrew/bin/ffmpeg)"
FFPROBE_BIN="$(command -v ffprobe || echo /opt/homebrew/bin/ffprobe)"
FFMPEG_DIR="$(cd "$(dirname "$FFMPEG_BIN")" && pwd)"

cat > "$INSTALL_DIR/host.sh" <<EOF
#!/bin/bash
DIR="\$(cd "\$(dirname "\$0")" && pwd)"
export PATH="$FFMPEG_DIR:$NODE_DIR:$DENO_DIR:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:\$PATH"
export YTSAVE_YTDLP="\$DIR/.venv/bin/yt-dlp"
export YTSAVE_FFMPEG="$FFMPEG_BIN"
export YTSAVE_FFPROBE="$FFPROBE_BIN"
export YTSAVE_NODE="$NODE_BIN"
export YTSAVE_DENO="$DENO_BIN"
exec "\$DIR/.venv/bin/python3" "\$DIR/host.py"
EOF
chmod +x "$INSTALL_DIR/host.sh"

MANIFEST_TMP="$(mktemp)"
cat > "$MANIFEST_TMP" <<EOF
{
  "name": "$HOST_NAME",
  "description": "YT Save Widget native host",
  "path": "$INSTALL_DIR/host.sh",
  "type": "stdio",
  "allowed_origins": [
    "chrome-extension://$EXT_ID/"
  ]
}
EOF

install_manifest() {
  local dir="$1"
  local label="$2"
  if mkdir -p "$dir" 2>/dev/null && [ -w "$dir" ]; then
    cp "$MANIFEST_TMP" "$dir/$HOST_NAME.json"
    echo "Зарегистрирован помощник для $label: $dir/$HOST_NAME.json"
    return 0
  fi
  echo "Нет прав на запись: $dir ($label)"
  return 1
}

install_manifest "$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts" "Google Chrome" || true
install_manifest "$HOME/Library/Application Support/Comet/NativeMessagingHosts" "Comet" || true
install_manifest "$HOME/Library/Application Support/Yandex/NativeMessagingHosts" "Яндекс Браузер (запасной путь)" || true

YANDEX_USER="$HOME/Library/Application Support/Yandex/YandexBrowser/NativeMessagingHosts"
if ! install_manifest "$YANDEX_USER" "Яндекс Браузер"; then
  echo "Каталог Яндекс Браузера принадлежит root. Пробую системный путь Chromium, который читает Яндекс."
fi

if [ -d "/Library/Application Support/Chromium/NativeMessagingHosts" ]; then
  install_manifest "/Library/Application Support/Chromium/NativeMessagingHosts" "Яндекс Браузер / Chromium system" || true
fi

if [ -d "/Library/Google/Chrome/NativeMessagingHosts" ] && [ -w "/Library/Google/Chrome/NativeMessagingHosts" ]; then
  install_manifest "/Library/Google/Chrome/NativeMessagingHosts" "Chrome system" || true
fi

rm -f "$MANIFEST_TMP"

echo
echo "Проверка помощника…"
HOST_SH="$INSTALL_DIR/host.sh" "$INSTALL_DIR/.venv/bin/python3" - <<'PY'
import json, os, struct, subprocess, sys
from pathlib import Path
host = Path(os.environ["HOST_SH"])
proc = subprocess.Popen([str(host)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
msg = json.dumps({"type": "ping"}).encode()
proc.stdin.write(struct.pack("<I", len(msg)) + msg)
proc.stdin.flush()
raw_len = proc.stdout.read(4)
length = struct.unpack("<I", raw_len)[0]
payload = json.loads(proc.stdout.read(length).decode())
proc.kill()
print(json.dumps(payload, ensure_ascii=False, indent=2))
if not payload.get("ready"):
    sys.exit(1)
PY

echo
echo "Готово. Дальше загрузите расширение вручную:"
echo "1. Откройте chrome://extensions , browser://extensions или аналог."
echo "2. Включите режим разработчика."
echo "3. Нажмите «Загрузить распакованное» и выберите:"
echo "   $EXT_DIR"
echo "4. ID расширения должен быть: $EXT_ID"
echo "После обновления host.py снова запустите этот установщик."
