FROM python:3.11-slim

# Install system dependencies (FFmpeg for video/audio processing)
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install python dependencies
RUN pip install --no-cache-dir yt-dlp

# Copy application files
COPY server.py /app/server.py
COPY web /app/web

EXPOSE 8081

ENV PORT=8081

CMD ["python", "server.py"]
