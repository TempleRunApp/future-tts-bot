FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY . .
RUN pip install --no-cache-dir edge-tts piper-tts pypdf Pillow
CMD ["sh","-c","python \"$(ls -1 bot_v*.py | sort -V | tail -1)\""]
