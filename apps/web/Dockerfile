# Aperture Social pages: Next.js (standalone output) on Cloud Run, behind IAP.
# Build with scripts/build-image.sh. Dependencies come from npm, at the versions
# and hashes in package-lock.json.

ARG NODE_IMAGE=node:22-alpine@sha256:0a7108bf6c7bf5de370ffb1a3ed6be93d405b43ff159f681a8d18c0e2bc2e402

FROM ${NODE_IMAGE} AS builder
ENV NEXT_TELEMETRY_DISABLED=1
WORKDIR /src

# Dependencies first, so code edits don't reinstall them.
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci

COPY . .
RUN npm run build

FROM ${NODE_IMAGE} AS prod
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=8080 \
    HOSTNAME=0.0.0.0
WORKDIR /app
# Standalone output: Next traces exactly the runtime files it needs.
COPY --from=builder --chown=node:node /src/.next/standalone ./
COPY --from=builder --chown=node:node /src/.next/static ./.next/static
USER node
# What this image was built from, shown in the app's footer. Last, so a new
# commit rebuilds nothing above it.
ARG BUILD_COMMIT=unknown
ARG BUILD_TIME=unknown
ENV BUILD_COMMIT=${BUILD_COMMIT} BUILD_TIME=${BUILD_TIME}
EXPOSE 8080
CMD ["node", "server.js"]
