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

# Production stage
FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS production

ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA

RUN apk add --no-cache curl=8.23.0-r0 busybox=1.37.0-r35 busybox-binsh=1.37.0-r35 ssl_client=1.37.0-r35 zlib=1.4-r0 && \
    mkdir -p /var/cache/nginx /tmp/nginx && \
    chown -R nginx:nginx /var/cache/nginx /tmp/nginx /usr/share/nginx/html

COPY web/nginx.conf /etc/nginx/nginx.conf.template
COPY web/docker-entrypoint.sh /docker-entrypoint.sh
COPY web/runtime-security.sh /runtime-security.sh
COPY --from=build /app/web/dist /usr/share/nginx/html

RUN chown -R nginx:nginx /usr/share/nginx/html /docker-entrypoint.sh /runtime-security.sh && \
    chmod 755 /docker-entrypoint.sh

USER nginx

ENV VITE_API_URL=/api
ENV VITE_AI_API_URL=/ai

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
  CMD curl -f http://localhost:3000/ || exit 1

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
