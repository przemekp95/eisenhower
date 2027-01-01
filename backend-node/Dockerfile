FROM node:26.15.1-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33 AS npm-source

# Build stage
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS build

USER root
RUN apk add --no-cache \
      nodejs-26=26.15.1-r0
COPY --from=npm-source /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN mkdir -p /usr/local/bin \
    && ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

ENV NODE_ENV=development
WORKDIR /app/backend-node

COPY backend-node/package.json backend-node/package-lock.json ./
COPY packages/api-client/package.json ../packages/api-client/package.json
COPY packages/api-client/index.js ../packages/api-client/index.js
COPY packages/api-client/index.d.ts ../packages/api-client/index.d.ts
RUN test "npm@$(npm -v)" = "$(node -p 'require("./package.json").packageManager')" && npm ci --no-audit --no-fund

COPY backend-node ./
COPY packages/api-client ../packages/api-client
RUN npm run build && npm prune --omit=dev

# Production stage
FROM cgr.dev/chainguard/wolfi-base@sha256:08fde33c72c0d405d41a7176291e445d12572ce9adc8fe494aa0be6e92f826a5 AS production

ARG RELEASE_SHA
LABEL org.opencontainers.image.revision=$RELEASE_SHA

USER root
RUN apk add --no-cache nodejs-26-minimal=26.15.1-r0
ADD --checksum=sha256:56a0cae044b6cc433971d964347401692a92ea0294e392753a3ebdaee54d8b84 https://truststore.pki.rds.amazonaws.com/eu-central-1/eu-central-1-bundle.pem /etc/ssl/certs/aws-rds-eu-central-1-bundle.pem
RUN chmod 0444 /etc/ssl/certs/aws-rds-eu-central-1-bundle.pem
RUN apk del --no-network --no-commit-hooks wolfi-base busybox apk-tools && /usr/bin/ldconfig

ENV NODE_ENV=production
ENV PORT=3001
ENV NODE_EXTRA_CA_CERTS=/etc/ssl/certs/aws-rds-eu-central-1-bundle.pem

WORKDIR /app

COPY --from=build --chown=65532:65532 /app/backend-node/package.json ./package.json
COPY --from=build --chown=65532:65532 /app/backend-node/package-lock.json ./package-lock.json
COPY --from=build --chown=65532:65532 /app/backend-node/node_modules ./node_modules
COPY --from=build --chown=65532:65532 /app/backend-node/dist ./dist
COPY --from=build --chown=65532:65532 /app/backend-node/prisma ./prisma

USER 65532:65532

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3001/health/ready').then((response) => process.exit(response.ok ? 0 : 1)).catch(() => process.exit(1))"]

EXPOSE 3001

CMD ["node", "dist/server.js"]

# Development stage
FROM build AS development

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3001/health/ready').then((response) => process.exit(response.ok ? 0 : 1)).catch(() => process.exit(1))"]

EXPOSE 3001

CMD ["npm", "run", "dev"]
