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

CMD ["npm", "start"]
