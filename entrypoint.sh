#!/bin/sh
set -eu

: "${TELEGRAM_API_ID:?Set TELEGRAM_API_ID from my.telegram.org}"
: "${TELEGRAM_API_HASH:?Set TELEGRAM_API_HASH from my.telegram.org}"
: "${BOT_TOKEN:?Set BOT_TOKEN from BotFather}"

mkdir -p /data/tg-bot-api /data/uploads

echo "Starting official Telegram Local Bot API server..."
telegram-bot-api \
  --api-id="$TELEGRAM_API_ID" \
  --api-hash="$TELEGRAM_API_HASH" \
  --local \
  --http-port=8081 \
  --dir=/data/tg-bot-api \
  --temp-dir=/data/tg-bot-api/tmp \
  --verbosity=1 &

API_PID=$!
echo "$API_PID" > /tmp/telegram-api.pid

python - <<'PY'
import time, requests, sys
url = "http://127.0.0.1:8081/"
for _ in range(90):
    try:
        requests.get(url, timeout=2)
        print("Local Bot API server is accepting connections.")
        break
    except Exception:
        time.sleep(2)
else:
    print("Local Bot API server did not start in time.", file=sys.stderr)
    sys.exit(1)
PY

exec python /app/bot.py
