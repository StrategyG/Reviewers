# GDE frontend image (P8, Compose profile `frontend`).
#
# NOTE: the frontend is a Phase 0 placeholder (see frontend/README.md
# — dependencies were not installed yet when this image was added).
# This image builds + serves that placeholder; it is opt-in only
# (docker compose --profile frontend up -d) and is NOT the
# production UI. Build: docker build -t gde-frontend:test ./frontend
FROM node:22-alpine

WORKDIR /app

COPY package.json package-lock.json ./
RUN npm ci

COPY next.config.js tsconfig.json ./
COPY src/ ./src/

RUN npm run build

EXPOSE 3000

# R3.1 (Fase 5): the placeholder UI answers GET /; wget is the
# busybox binary shipped in node:22-alpine (no curl in the image).
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1

CMD ["npm", "start"]
