FROM python:3.11-slim

# Install system dependencies (FFmpeg for media processing)
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg curl ca-certificates unzip && \
    rm -rf /var/lib/apt/lists/*

# Install Deno JS runtime (default runtime required by yt-dlp EJS challenge solver)
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno

WORKDIR /app

# Upgrade to latest yt-dlp with EJS + curl_cffi support
RUN pip install --no-cache-dir -U "yt-dlp[default]"

# Force cache busting on Render builds
ARG BUILD_ID=20261201_v240
ENV APP_VERSION=2.4.0

# Copy application files
COPY server.py /app/server.py
COPY web /app/web

EXPOSE 8081

ENV PORT=8081

CMD ["python", "server.py"]
