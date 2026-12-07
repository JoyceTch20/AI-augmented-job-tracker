# syntax=docker/dockerfile:1
# Build context: repository root (needs the pnpm workspace files).
FROM node:24-slim AS build
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm install -g pnpm@12.26.0
WORKDIR /repo
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json apps/web/
RUN pnpm install --frozen-lockfile --filter @careerpilot/web...
COPY apps/web apps/web
COPY packages/api-contract packages/api-contract
RUN pnpm --filter @careerpilot/web build

FROM node:24-slim
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
WORKDIR /app
COPY --from=build --chown=node /repo/apps/web/.next/standalone ./
COPY --from=build --chown=node /repo/apps/web/.next/static ./apps/web/.next/static
USER node
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
