# Role-specific CPU images. GPU inference remains a private external adapter.
# Wolfi packages keep the complete runtime inventory visible to Syft and Grype.
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS python-builder

ENV PIP_NO_CACHE_DIR=on \
    PIP_DISABLE_PIP_VERSION_CHECK=on \
    PIP_DEFAULT_TIMEOUT=100

WORKDIR /app
RUN apk add --no-cache \
      python-3.11=3.11.18-r2 \
      py3.11-pip=26.2.1-r0 \
    && mkdir -p /opt/python

FROM python-builder AS requirements-source
COPY requirements-pillow.txt requirements-boundary.txt requirements-ml.txt requirements-classifier.txt requirements-knowledge.txt requirements-ingest.txt requirements.txt ./

FROM requirements-source AS dependencies-boundary
RUN python3.11 -m pip install --target /opt/python --requirement requirements-boundary.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image

FROM dependencies-boundary AS dependencies-ml
RUN python3.11 -m pip install --target /opt/python --upgrade --requirement requirements-ml.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image

# Only the image-processing roles need Pillow's source-build toolchain.
FROM dependencies-ml AS imaging-builder
RUN apk add --no-cache build-base=1-r11 python-3.11-dev=3.11.18-r2 \
      libjpeg-turbo-dev=3.2.2-r0 zlib-dev=1.4-r1 tiff-dev=4.7.2-r6 freetype-dev=2.15.0-r0 \
      libwebp-dev=1.6.0-r8 lcms2-dev=2.20-r2 openjpeg-dev=2.5.4-r5 libavif-dev=1.4.2-r5

FROM imaging-builder AS dependencies-classifier
RUN python3.11 -m pip install --target /opt/python --upgrade --requirement requirements-classifier.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image --require-pillow

FROM imaging-builder AS dependencies-knowledge
RUN python3.11 -m pip install --target /opt/python --upgrade --requirement requirements-knowledge.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image --require-pillow

FROM dependencies-knowledge AS dependencies-ingest
RUN python3.11 -m pip install --target /opt/python --upgrade --requirement requirements-ingest.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image --require-pillow

FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS runtime-base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/python \
    HF_HOME=/home/app/.cache/huggingface \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app
USER root
RUN apk add --no-cache python-3.11=3.11.18-r2 \
    && mkdir -p /app/data /app/logs /home/app/.cache/huggingface \
    && chown -R 65532:65532 /app /home/app

RUN python3.11 -c "import sqlite3"

FROM runtime-base AS boundary
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=boundary
COPY --from=dependencies-boundary /opt/python /opt/python
COPY --chown=65532:65532 app ./app
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD python3.11 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"
EXPOSE 8000
CMD ["python3.11", "-m", "uvicorn", "app.api_boundary:from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

# Pin the exact Polish and orientation weights from the previous APKs.
FROM scratch AS ocr-data
ADD --checksum=sha256:179e91afb3232949288a4e186de44eb0beffb6a295283bebf4af35a36b380b3c https://raw.githubusercontent.com/tesseract-ocr/tessdata/ced78752cc61322fb554c280d13360b35b8684e4/pol.traineddata /pol.traineddata
ADD --checksum=sha256:e19f2ae860792fdf372cf48d8ce70ae5da3c4052962fe22e9de1f680c374bb0e https://raw.githubusercontent.com/tesseract-ocr/tessdata/ced78752cc61322fb554c280d13360b35b8684e4/osd.traineddata /osd.traineddata

FROM runtime-base AS imaging-runtime
RUN apk add --no-cache libjpeg-turbo=3.2.2-r0 zlib=1.4-r1 tiff=4.7.2-r6 freetype=2.15.0-r0 \
      libwebp=1.6.0-r8 lcms2=2.20-r2 openjpeg=2.5.4-r5 libavif=1.4.2-r5 libxcb=1.17.0-r20

FROM imaging-runtime AS classifier
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=classifier
USER root
RUN apk add --no-cache \
      libgomp=16.2.0-r5 \
      tesseract=5.5.2-r8 \
      tesseract-eng=5.5.2-r8
COPY --from=ocr-data --chmod=0644 /*.traineddata /usr/share/tessdata/
RUN tesseract --list-langs | grep -Fx pol
COPY --from=dependencies-classifier /opt/python /opt/python
COPY --chown=65532:65532 . .
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=5 \
  CMD python3.11 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"
EXPOSE 8000
CMD ["python3.11", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM imaging-runtime AS knowledge
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=knowledge
USER root
RUN apk add --no-cache libgomp=16.2.0-r5
COPY --from=dependencies-knowledge /opt/python /opt/python
COPY --chown=65532:65532 . .
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=5 \
  CMD python3.11 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"
EXPOSE 8000
CMD ["python3.11", "-m", "uvicorn", "app.knowledge_runtime:from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM imaging-runtime AS ingest
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=ingest
USER root
RUN apk add --no-cache \
      libgomp=16.2.0-r5 \
      libmagic=5.48-r5 \
      mesa-gl=26.3.2-r0 \
      poppler-utils=26.12.0-r0 \
      tesseract=5.5.2-r8 \
      tesseract-eng=5.5.2-r8
COPY --from=ocr-data --chmod=0644 /*.traineddata /usr/share/tessdata/
RUN tesseract --list-langs | grep -Fx pol
COPY --from=dependencies-ingest /opt/python /opt/python
COPY --chown=65532:65532 . .
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=5 \
  CMD python3.11 -c "from app.config import load_settings; from app.jobs import SqliteJobQueue; age=SqliteJobQueue(load_settings().jobs_database_path).latest_worker_heartbeat_age_seconds(); raise SystemExit(0 if age is not None and age < 60 else 1)"
CMD ["python3.11", "-m", "app.worker_runtime"]

# Compatibility target for existing builders; it intentionally maps to classifier.
FROM classifier AS production

FROM dependencies-ingest AS development
COPY --chown=65532:65532 . .
RUN python3.11 -m pip install --target /opt/python --upgrade --requirement requirements-dev.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.11 /tmp/remove_imagemath.py --image --require-pillow
ENV PYTHONPATH=/opt/python
USER 65532:65532
CMD ["python3.11", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
