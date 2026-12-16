# syntax=docker/dockerfile:1
# Sense: Echolot's optional audio-analysis sidecar (sense.py). The model weights (CC BY-NC-SA 4.0) are not in the
# image: it fetches them into /models once their licence is accepted.

# ffmpeg 7.1 as Debian 13 has it, with its own decoders only. Debian's package pulls in about 450 MB of video
# and GPU libraries; this one decodes the same samples.
FROM python:3.11-slim AS ffmpeg
ARG FFMPEG_VERSION=7.1.5 \
    FFMPEG_SHA256=de668509caf9e35e3cd162473441fdb29538c6d96ed080292b3cf9e6fc5d558f
RUN apt-get update && apt-get install -y --no-install-recommends build-essential nasm pkg-config curl \
    ca-certificates xz-utils zlib1g-dev \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
# ffmpeg.org sometimes drops CI runners. Debian has the same tarball.
RUN for url in "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" \
        "https://deb.debian.org/debian/pool/main/f/ffmpeg/ffmpeg_${FFMPEG_VERSION}.orig.tar.xz"; do \
      curl -fsSL --retry 3 --retry-all-errors --connect-timeout 30 -o ffmpeg.tar.xz "$url" \
      && echo "${FFMPEG_SHA256}  ffmpeg.tar.xz" | sha256sum -c - && break; rm -f ffmpeg.tar.xz; done \
    && test -f ffmpeg.tar.xz && tar xJf ffmpeg.tar.xz && cd "ffmpeg-${FFMPEG_VERSION}" \
    && ./configure --prefix=/usr/local --enable-static --disable-shared --disable-debug --disable-doc \
       --disable-ffplay --disable-ffprobe --disable-autodetect --disable-hwaccels --disable-devices --disable-network \
       --disable-encoders --enable-encoder=pcm_f32le --disable-muxers --enable-muxer=pcm_f32le --enable-zlib \
    && make -j "$(nproc)" && install -s -m 755 ffmpeg /usr/local/bin/ffmpeg

FROM python:3.11-slim
LABEL org.opencontainers.image.title="Echolot Sense" \
      org.opencontainers.image.description="Optional audio analysis for Echolot: genres, moods, tempo and key" \
      org.opencontainers.image.source="https://github.com/Zweisteinium/echolot" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later"
RUN pip install --no-cache-dir "essentia-tensorflow==2.1b6.dev1389" "numpy==1.26.4" \
    && mkdir -p /models /music && chown 1000:1000 /models
COPY --from=ffmpeg /usr/local/bin/ffmpeg /usr/local/bin/
COPY sense.py /app/sense.py
ENV PYTHONUNBUFFERED=1 \
    HOME=/tmp \
    SENSE_MUSIC=/music \
    SENSE_MODELS=/models \
    SENSE_PORT=8492 \
    SENSE_WORKERS=2 \
    OPENBLAS_NUM_THREADS=1
EXPOSE 8492
USER 1000:1000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"SENSE_PORT\"]}/healthz', timeout=4)"]
CMD ["python", "/app/sense.py"]
