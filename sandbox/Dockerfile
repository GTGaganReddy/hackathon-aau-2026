# Code interpreter for the agent: runs code on a copy of one conversation's files, never on the host.
# Build once:  docker build -t clause-sandbox sandbox
FROM python:3.13-slim

# LibreOffice for real Word <-> PDF conversion; fonts so documents render like in Word
RUN apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui fonts-dejavu fonts-liberation fonts-crosextra-carlito fonts-crosextra-caladea \
        curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir python-docx pymupdf pdf2docx pillow requests openpyxl reportlab pandas

# unprivileged user; /work is the conversation's folder (inputs/ read, out/ for results)
RUN useradd -m -u 1000 agent && mkdir -p /work && chown agent /work
USER agent
WORKDIR /work
ENV HOME=/home/agent PYTHONUNBUFFERED=1
