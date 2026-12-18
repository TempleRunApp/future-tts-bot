FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
COPY bot.py bot.py
COPY fxdata.py fxdata.py
RUN pip install --no-cache-dir edge-tts piper-tts pypdf Pillow
CMD ["python","bot.py"]
