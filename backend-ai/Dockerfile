# Role-specific CPU images. GPU inference remains a private external adapter.
# Wolfi packages keep the complete runtime inventory visible to Syft and Grype.
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS python-builder

ENV PIP_NO_CACHE_DIR=on \
    PIP_DISABLE_PIP_VERSION_CHECK=on \
    PIP_DEFAULT_TIMEOUT=100

WORKDIR /app
RUN apk add --no-cache \
      python-3.14=3.14.11_git20261230-r0 \
      py3.14-pip=26.3.1-r0 \
    && mkdir -p /opt/python

FROM python-builder AS requirements-source
COPY requirements-pillow.txt requirements-boundary.txt requirements-ml.txt requirements-classifier.txt requirements-knowledge.txt requirements-ingest.txt requirements.txt ./

FROM requirements-source AS dependencies-boundary
RUN python3.14 -m pip install --target /opt/python --requirement requirements-boundary.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image

FROM dependencies-boundary AS dependencies-ml
RUN python3.14 -m pip install --target /opt/python --upgrade --requirement requirements-ml.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image

# Only the image-processing roles need Pillow's source-build toolchain.
FROM dependencies-ml AS imaging-builder
RUN apk add --no-cache build-base=1-r11 python-3.14-dev=3.14.11_git20261230-r0 \
      libjpeg-turbo-dev=3.2.2-r0 zlib-dev=1.4-r1 tiff-dev=4.7.2-r6 freetype-dev=2.15.0-r0 \
      libwebp-dev=1.6.0-r8 lcms2-dev=2.20-r2 openjpeg-dev=2.5.4-r5 libavif-dev=1.4.2-r5

FROM imaging-builder AS dependencies-classifier
RUN python3.14 -m pip install --target /opt/python --upgrade --requirement requirements-classifier.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image --require-pillow

FROM imaging-builder AS dependencies-knowledge
RUN python3.14 -m pip install --target /opt/python --upgrade --requirement requirements-knowledge.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image --require-pillow

# Both inference readers require OpenCV. Build their exact distributions
# without the unused bundled multimedia libraries in the published wheels.
FROM imaging-builder AS opencv-wheels
RUN apk add --no-cache cmake=4.5.2-r0 linux-headers=7.4-r0 ccache=4.14.4-r0 openjpeg-static=2.5.4-r5 openjpeg-tools=2.5.4-r5
ADD --checksum=sha256:3d4a901a458e9503c92610f237850cfc970c66b3f1cc94f45f2942715280ebab https://files.pythonhosted.org/packages/24/a2/97d6867da049747d3cd39ddddbe31d421eec42a2f4edadd2e20d5a84b1da/opencv_python-5.1.0.95.tar.gz /sources/opencv_python-5.1.0.95.tar.gz
ADD --checksum=sha256:9002add14b121b9a0d64dcaff48e5cac69a7987efcf2847f7db075c2d3b9633b https://files.pythonhosted.org/packages/6b/51/33b8c7255f3bdd920d6238aa478faf1e2136d5a51f17d826c13902ca7195/opencv_python_headless-5.1.0.95.tar.gz /sources/opencv_python_headless-5.1.0.95.tar.gz
ENV CMAKE_BUILD_PARALLEL_LEVEL=5 CMAKE_ARGS="-DWITH_FFMPEG=OFF -DWITH_GSTREAMER=OFF -DWITH_IPP=OFF -DWITH_ITT=OFF -DWITH_OPENEXR=OFF -DWITH_QT=OFF -DWITH_GTK=OFF -DWITH_OPENCL=OFF -DCPU_DISPATCH= -DENABLE_CCACHE=ON -DBUILD_LIST=python3,core,imgproc,imgcodecs,features2d,calib3d,photo,objdetect,dnn,videoio"
RUN --mount=type=cache,target=/root/.cache/ccache python3.14 -m pip wheel --no-deps --wheel-dir /wheels /sources/*.tar.gz
RUN set -e; for pkg in opencv_python opencv_python_headless; do set -- /wheels/"$pkg"-5.1.0.95-*.whl; test "$#" -eq 1 && test -f "$1" || exit 1; echo "$pkg @ file://$1"; done >/wheels/constraints.txt

FROM dependencies-knowledge AS dependencies-ingest
COPY --from=opencv-wheels /wheels /wheels
RUN python3.14 -m pip install --target /opt/python --upgrade --constraint /wheels/constraints.txt --requirement requirements-ingest.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image --require-pillow

# Keep SQLite queue support without the unused FTS5 extension.
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS sqlite-build
RUN apk add --no-cache build-base=1-r11 glibc-2.44-dev=2.44-r38 readline-dev=8.3-r4 tcl-dev=9.1.0-r3 unzip=6.0-r9
ADD --checksum=sha256:253298b330bb5c78035db3334610b7aad3f03f92f6079a667ab22d58e3c91a8f https://www.sqlite.org/2026/sqlite-src-3550000.zip /src.zip
RUN unzip -q /src.zip
WORKDIR /sqlite-src-3550000
ENV TCL_LIBRARY=/usr/library
RUN CFLAGS="-O2 -DSQLITE_ENABLE_FTS4 -DSQLITE_ENABLE_FTS3_PARENTHESIS -DSQLITE_ENABLE_FTS3 -DSQLITE_ENABLE_COLUMN_METADATA -DSQLITE_SECURE_DELETE -DSQLITE_ENABLE_UNLOCK_NOTIFY -DSQLITE_ENABLE_RTREE -DSQLITE_ENABLE_GEOPOLY -DSQLITE_USE_URI -DSQLITE_ENABLE_DBSTAT_VTAB -DSQLITE_MAX_VARIABLE_NUMBER=250000 -DSQLITE_ENABLE_SESSION -DSQLITE_ENABLE_PREUPDATE_HOOK" \
    ./configure --prefix=/usr --soname=legacy --enable-threadsafe --enable-static --enable-load-extension --enable-fts3 --disable-fts5 \
 && make -j2 libsqlite3.so && strip --strip-unneeded libsqlite3.so

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS sqlite-apk
RUN apk add --no-cache abuild=3.17.0-r0 openssl=3.5.10-r0 tar=1.35-r5 findutils=4.10.0-r1
COPY --from=sqlite-build /sqlite-src-3550000/libsqlite3.so /sqlite.so
RUN --mount=type=tmpfs,target=/keys --mount=type=bind,source=scripts/package-sqlite.sh,target=/package.sh sh /package.sh

FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS runtime-base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/opt/python \
    HF_HOME=/home/app/.cache/huggingface \
    TOKENIZERS_PARALLELISM=false

WORKDIR /app
USER root
RUN apk add --no-cache python-3.14=3.14.11_git20261230-r0 \
    && mkdir -p /app/data /app/logs /home/app/.cache/huggingface \
    && chown -R 65532:65532 /app /home/app

RUN --mount=from=sqlite-apk,source=/out,target=/sqlite,ro \
    apk info -e sqlite-libs=3.55.0-r0 \
    && apk --keys-dir /sqlite verify /sqlite/*.apk \
    && apk --keys-dir /sqlite --no-network add /sqlite/*.apk \
    && apk info -P sqlite-libs | grep -Fx eisenhower-sqlite-no-fts5=3.55.0-r0 \
    && python3.14 -c "import sqlite3; assert sqlite3.connect(':memory:').execute(\"SELECT sqlite_compileoption_used('ENABLE_FTS5')\").fetchone() == (0,)"

FROM runtime-base AS boundary
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=boundary
COPY --from=dependencies-boundary /opt/python /opt/python
COPY --chown=65532:65532 app ./app
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
  CMD ["python3.14", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
EXPOSE 8000
CMD ["python3.14", "-m", "uvicorn", "app.api_boundary:from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS tesseract-build
RUN apk add --no-cache build-base=1-r11 cmake=4.5.2-r0 leptonica-dev=1.87.0-r3 curl-dev=8.24.0-r0 pkgconf=3.0.12-r0
RUN apk add --no-cache giflib-dev=6.1.3-r5
ADD --checksum=sha256:6235ea0dae45ea137f59c09320406f5888383741924d98855bd2ce0d16b54f21 https://codeload.github.com/tesseract-ocr/tesseract/tar.gz/refs/tags/5.5.2 /src.tar.gz
RUN <<'COMPILE'
set -eo pipefail
tar -xzf /src.tar.gz
cmake -S tesseract-5.5.2 -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=/usr \
  -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=ON -DBUILD_TRAINING_TOOLS=OFF -DDISABLE_ARCHIVE=ON
cmake --build build --parallel 2
DESTDIR=/stage cmake --install build --strip
mkdir -p /pkg/usr/lib /pkg/usr/share/licenses/tesseract
cp -a /stage/usr/bin /stage/usr/share /pkg/usr/
cp -a /stage/usr/lib/libtesseract.so.* /pkg/usr/lib/
cp tesseract-5.5.2/LICENSE /pkg/usr/share/licenses/tesseract/
readelf -d /pkg/usr/bin/tesseract /pkg/usr/lib/libtesseract.so.5.5.2 \
  | awk -F '[][]' '/NEEDED/ && $2 !~ /^libtesseract[.]so/ {print "depend = so:" $2}' | sort -u >/depends
grep -q 'depend = so:libc.so.6' /depends
if grep -q libarchive /depends; then exit 1; fi
COMPILE

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS tesseract-apk
RUN apk add --no-cache abuild=3.17.0-r0 openssl=3.5.10-r0 tar=1.35-r5 findutils=4.10.0-r1
COPY --from=tesseract-build /pkg /pkg
COPY --from=tesseract-build /depends /depends
RUN --mount=type=tmpfs,target=/keys <<'BUILD'
set -e
# Build-only APK v2. The private key lives exclusively on the tmpfs mount.
. /usr/share/abuild/functions.sh
set -o pipefail
mkdir -p /out
cd /pkg
export SOURCE_DATE_EPOCH=1796601600
find . -mindepth 1 -printf '%P\0' | sort -z | apk_tar -T - >/data.tar
abuild-tar --hash --cut </data.tar >/hashed.tar
dd if=/dev/zero bs=512 count=2 >>/hashed.tar
gzip -n -9 </hashed.tar >/data.tar.gz
cat >.PKGINFO <<'PKG'
pkgname = tesseract
pkgver = 5.5.2-r8
pkgdesc = Eisenhower Tesseract OCR without archive support or training tools
url = https://github.com/tesseract-ocr/tesseract
arch = x86_64
origin = tesseract
packager = Eisenhower
license = Apache-2.0
provides = cmd:tesseract=5.5.2-r8
provides = so:libtesseract.so.5.5=0
provides = eisenhower-tesseract-no-archive=5.5.2-r8
PKG
cat /depends >>.PKGINFO
echo "size = $(du -sk . | awk '{ print $1 * 1024 }')" >>.PKGINFO
echo "datahash = $(sha256sum /data.tar.gz | cut -d' ' -f1)" >>.PKGINFO
apk_tar --blocking-factor=1 .PKGINFO >/control.tar
cat /control.tar | abuild-tar --cut >/cut.tar
gzip -n -9 </cut.tar >/control.tar.gz
openssl genrsa -out /keys/ocr.rsa 3072
openssl rsa -in /keys/ocr.rsa -pubout -out /out/ocr.rsa.pub
abuild-sign -k /keys/ocr.rsa -p /out/ocr.rsa.pub /control.tar.gz
name=$(sed -n 's/^pkgname = //p' .PKGINFO)
version=$(sed -n 's/^pkgver = //p' .PKGINFO)
cat /control.tar.gz /data.tar.gz >"/out/$name-$version.apk"
BUILD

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
      libgomp=16.2.0-r5
RUN --mount=from=tesseract-apk,source=/out,target=/ocr,ro \
    --mount=from=tesseract-apk,source=/out/ocr.rsa.pub,target=/etc/apk/keys/ocr.rsa.pub,ro \
    apk --keys-dir /ocr verify /ocr/*.apk \
    && apk add --no-cache /ocr/*.apk tesseract-eng=5.5.2-r8 \
    && apk info -P tesseract | grep -Fx eisenhower-tesseract-no-archive=5.5.2-r8 \
    && ! apk info -e libarchive
ENV TESSDATA_PREFIX=/usr/share/tessdata
COPY --from=ocr-data --chmod=0644 /*.traineddata /usr/share/tessdata/
RUN tesseract --list-langs >/tmp/languages && for lang in pol eng osd; do grep -Fx "$lang" /tmp/languages || exit 1; done && rm /tmp/languages
COPY --from=dependencies-classifier /opt/python /opt/python
COPY --chown=65532:65532 . .
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=5 \
  CMD ["python3.14", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
EXPOSE 8000
CMD ["python3.14", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM imaging-runtime AS knowledge
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=knowledge
USER root
RUN apk add --no-cache libgomp=16.2.0-r5
COPY --from=dependencies-knowledge /opt/python /opt/python
COPY --chown=65532:65532 . .
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=5 \
  CMD ["python3.14", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/ready', timeout=3)"]
EXPOSE 8000
CMD ["python3.14", "-m", "uvicorn", "app.knowledge_runtime:from_environment", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

FROM imaging-runtime AS ingest
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA \
      eisenhower.runtime.role=ingest
USER root
RUN apk add --no-cache \
      libgomp=16.2.0-r5 \
      libmagic=5.48-r5 \
      mesa-gl=26.3.2-r0 \
      poppler-utils=26.12.0-r0
RUN --mount=from=tesseract-apk,source=/out,target=/ocr,ro \
    --mount=from=tesseract-apk,source=/out/ocr.rsa.pub,target=/etc/apk/keys/ocr.rsa.pub,ro \
    apk --keys-dir /ocr verify /ocr/*.apk \
    && apk add --no-cache /ocr/*.apk tesseract-eng=5.5.2-r8 \
    && apk info -P tesseract | grep -Fx eisenhower-tesseract-no-archive=5.5.2-r8 \
    && ! apk info -e libarchive
ENV TESSDATA_PREFIX=/usr/share/tessdata
COPY --from=ocr-data --chmod=0644 /*.traineddata /usr/share/tessdata/
RUN tesseract --list-langs >/tmp/languages && for lang in pol eng osd; do grep -Fx "$lang" /tmp/languages || exit 1; done && rm /tmp/languages
COPY --from=dependencies-ingest /opt/python /opt/python
RUN python3.14 -c "import cv2, numpy; assert not cv2.videoio_registry.hasBackend(cv2.CAP_FFMPEG); a=numpy.zeros((8,8),numpy.uint8); assert cv2.imdecode(cv2.imencode('.png',a)[1],0).shape == a.shape"
COPY --chown=65532:65532 . .
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig
USER 65532:65532
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s --retries=5 \
  CMD ["python3.14", "-c", "from app.config import load_settings; from app.jobs import SqliteJobQueue; age=SqliteJobQueue(load_settings().jobs_database_path).latest_worker_heartbeat_age_seconds(); raise SystemExit(0 if age is not None and age < 60 else 1)"]
CMD ["python3.14", "-m", "app.worker_runtime"]

# Compatibility target for existing builders; it intentionally maps to classifier.
FROM classifier AS production

FROM dependencies-ingest AS development
COPY --chown=65532:65532 . .
RUN python3.14 -m pip install --target /opt/python --upgrade --requirement requirements-dev.txt
RUN --mount=type=bind,source=scripts/remove_imagemath.py,target=/tmp/remove_imagemath.py PYTHONPATH=/opt/python python3.14 /tmp/remove_imagemath.py --image --require-pillow
ENV PYTHONPATH=/opt/python
USER 65532:65532
CMD ["python3.14", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
