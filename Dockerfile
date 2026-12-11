FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# ffmpeg (audio/video ke liye) + build tools (tgcrypto wagairah ke liye)
RUN apt-get update && apt-get install -y --no-install-recommends \
        ffmpeg git curl ca-certificates gcc build-essential \
    && rm -rf /var/lib/apt/lists/*

# Deno = JavaScript runtime, naye YouTube ke liye yt-dlp ko chahiye
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

CMD ["python", "bot.py"]
