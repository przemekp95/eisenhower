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
RUN --mount=type=tmpfs,target=/keys --mount=type=bind,source=backend-ai/scripts/package-sqlite.sh,target=/package.sh sh /package.sh

FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS builder

ENV PIP_NO_CACHE_DIR=on \
    PIP_DISABLE_PIP_VERSION_CHECK=on

WORKDIR /app/mcp
RUN apk add --no-cache \
      python-3.14=3.14.11_git20261230-r0 \
      py3.14-pip=26.3.1-r0 \
    && mkdir -p /opt/python

COPY mcp/eisenhower_adapter/pyproject.toml ./pyproject.toml
COPY mcp/eisenhower_adapter/eisenhower_mcp ./eisenhower_mcp
RUN python3.14 -m pip install --target /opt/python .

FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS production

ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/python/bin:${PATH} \
    PYTHONPATH=/opt/python:/app/backend-ai

WORKDIR /app/mcp
USER root
RUN apk add --no-cache python-3.14=3.14.11_git20261230-r0 \
    && mkdir -p /app/audit /app/backend-ai/app /run/eisenhower \
    && chown -R 65532:65532 /app /run/eisenhower

COPY --from=builder --chown=65532:65532 /opt/python /opt/python
COPY --chown=65532:65532 mcp/eisenhower_adapter/audit_runtime/__init__.py /app/backend-ai/app/__init__.py
COPY --chown=65532:65532 backend-ai/app/audit.py /app/backend-ai/app/audit.py
COPY --chown=65532:65532 mcp/eisenhower_adapter/docker-entrypoint.sh /usr/local/bin/eisenhower-mcp-entrypoint
RUN chmod 0755 /usr/local/bin/eisenhower-mcp-entrypoint

RUN --mount=from=sqlite-apk,source=/out,target=/sqlite,ro \
    apk info -e sqlite-libs=3.55.0-r0 \
    && apk --keys-dir /sqlite verify /sqlite/*.apk \
    && apk --keys-dir /sqlite --no-network add /sqlite/*.apk \
    && apk info -P sqlite-libs | grep -Fx eisenhower-sqlite-no-fts5=3.55.0-r0 \
    && python3.14 -c "import sqlite3; assert sqlite3.connect(':memory:').execute(\"SELECT sqlite_compileoption_used('ENABLE_FTS5')\").fetchone() == (0,)"

RUN apk add --no-cache dash=0.5.13.6-r0
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig
USER 65532:65532
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python3.14", "-c", "import socket; socket.create_connection(('127.0.0.1', 8000), 3).close()"]
ENTRYPOINT ["eisenhower-mcp-entrypoint"]
