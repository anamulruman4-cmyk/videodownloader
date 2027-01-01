# Build the official Telegram Local Bot API server from source.
FROM ubuntu:24.04 AS telegram-api-builder
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
    git gperf cmake build-essential zlib1g-dev libssl-dev ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
RUN git clone --recursive --depth 1 https://github.com/tdlib/telegram-bot-api.git
WORKDIR /src/telegram-bot-api
RUN mkdir build && cd build \
    && cmake -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr/local .. \
    && cmake --build . --target install -j2

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends \
    libssl3 zlib1g ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/*
COPY --from=telegram-api-builder /usr/local/bin/telegram-bot-api /usr/local/bin/telegram-bot-api
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt yt-dlp
COPY bot.py entrypoint.sh ./
RUN chmod +x /app/entrypoint.sh && mkdir -p /data/uploads /data/tg-bot-api
EXPOSE 10000
CMD ["/app/entrypoint.sh"]
