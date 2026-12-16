FROM python:3.11-slim

# ffmpeg is for Whisper. gcc is for webrtcvad (a Resemblyzer dependency), which
# is published as source only.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg gcc libc6-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# CPU-only torch: the default Linux wheel pulls large CUDA libraries. Pinned
# because newer versions reject the setuptools pin in requirements.txt, and pip
# would then replace this one with the CUDA build.
RUN pip install --no-cache-dir torch==2.12.1 --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY fixtures ./fixtures
COPY scripts ./scripts

ENV WHISPER_MODEL=tiny
ENV SUMMARY_MODE=mock
ENV DATABASE_URL=sqlite:////data/meetings.db

RUN mkdir -p /data

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
