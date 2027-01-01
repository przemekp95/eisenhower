# Build stage
FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS build

WORKDIR /app/web

COPY web/package.json web/package-lock.json ./
COPY packages/api-client/package.json ../packages/api-client/package.json
COPY packages/api-client/index.js ../packages/api-client/index.js
COPY packages/api-client/index.d.ts ../packages/api-client/index.d.ts
RUN test "npm@$(npm -v)" = "$(node -p 'require("./package.json").packageManager')" && npm ci --no-audit --no-fund

COPY web ./
COPY packages/api-client ../packages/api-client
RUN npm run build

# Install a complete, inventoried runtime without the builder's BusyBox applets.
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS web-runtime
USER root
RUN mkdir -p /runtime/etc/apk && \
    cp -R /etc/apk/keys /etc/apk/repositories /runtime/etc/apk/ && \
    apk --root /runtime --initdb --no-cache add \
      nginx-mainline=1.31.11-r0 dash-binsh=0.5.13.6-r0 coreutils=9.13-r0 \
      sed=4.10-r6 grep=3.12-r12 wget=1.25.0-r21

# Match the official image's non-root account and bootstrap log destination.
RUN ! grep -Eq '^nginx:|^[^:]*:[^:]*:101:' /runtime/etc/passwd /runtime/etc/group && \
    echo 'nginx:x:101:' >> /runtime/etc/group && \
    echo 'nginx:x:101:101:nginx:/var/lib/nginx:/sbin/nologin' >> /runtime/etc/passwd && \
    ln -s /dev/stderr /runtime/var/lib/nginx/logs/error.log

# Production stage
FROM scratch AS production
ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA

COPY --from=web-runtime /runtime/ /
COPY web/nginx.conf /etc/nginx/nginx.conf.template
COPY --chmod=755 web/docker-entrypoint.sh /docker-entrypoint.sh
COPY web/runtime-security.sh /runtime-security.sh
COPY --from=build --chown=nginx:nginx /app/web/dist /usr/share/nginx/html

USER nginx

ENV VITE_API_URL=/api
ENV VITE_AI_API_URL=/ai

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD ["wget", "--no-config", "--no-proxy", "--max-redirect=0", "-qO", "/dev/null", "http://127.0.0.1:3000/"]

CMD ["/docker-entrypoint.sh"]

# Development stage
FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS development

WORKDIR /app/web
RUN chown node:node /app /app/web

USER node

COPY --chown=node:node web/package.json web/package-lock.json ./
COPY --chown=node:node packages/api-client/package.json ../packages/api-client/package.json
COPY --chown=node:node packages/api-client/index.js ../packages/api-client/index.js
COPY --chown=node:node packages/api-client/index.d.ts ../packages/api-client/index.d.ts
RUN test "npm@$(npm -v)" = "$(node -p 'require("./package.json").packageManager')" && npm ci --no-audit --no-fund

COPY --chown=node:node web ./
COPY --chown=node:node packages/api-client ../packages/api-client

EXPOSE 5173

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -q -O - http://localhost:5173/ >/dev/null || exit 1

CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0"]
