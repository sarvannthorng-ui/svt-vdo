FROM python:3.11-slim

# Install system dependencies (FFmpeg for media processing, Node.js for yt-dlp JS challenge solving)
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg curl nodejs && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Upgrade to latest yt-dlp
RUN pip install --no-cache-dir -U yt-dlp

# Force cache busting on Render builds
ARG BUILD_ID=20261130_v230
ENV APP_VERSION=2.3.0

# Copy application files
COPY server.py /app/server.py
COPY web /app/web

EXPOSE 8081

ENV PORT=8081

CMD ["python", "server.py"]
