# ClauseIQ console.
#
# The language model deliberately stays OUTSIDE this image. Baking a 3.3 GB model into
# a container would make the image enormous and the build slow, and Ollama already
# manages model storage well on the host. The container talks to the host's Ollama over
# the host gateway, which also keeps the "inference is local" property intact: the model
# runs on your machine either way.
#
#   docker build -t clauseiq:latest .
#   docker run --rm -p 127.0.0.1:8501:8501 \
#     -e OLLAMA_HOST=http://host.docker.internal:11434 \
#     -v "$(pwd)/data:/app/data" clauseiq:latest
#
# On Linux, add --add-host=host.docker.internal:host-gateway.

FROM python:3.11-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/src

# tesseract is the preferred OCR engine. Debian ships a binary package, so the hour-long
# source build this needs on macOS Homebrew is not a problem here.
RUN apt-get update && apt-get install -y --no-install-recommends \
        tesseract-ocr \
        libtesseract-dev \
        libgl1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first, so edits to source do not invalidate the dependency layer.
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY src/ ./src/
COPY app/ ./app/
COPY scripts/ ./scripts/
COPY prompts/ ./prompts/
COPY config.yaml Makefile ./
# The reference corpus, labels and response cache are part of the deliverable: they are
# meant to let the container replay the published results without running a model. This
# image has never been built, so that is untested.
COPY data/reference/ ./data/reference/
COPY data/labels/ ./data/labels/
COPY data/cache/ ./data/cache/
COPY data/qa_set.json ./data/

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD python -c "import urllib.request; \
urllib.request.urlopen('http://localhost:8501/_stcore/health').read()" || exit 1

CMD ["streamlit", "run", "app/main.py", \
     "--server.port=8501", "--server.address=0.0.0.0", \
     "--server.headless=true", "--browser.gatherUsageStats=false"]
