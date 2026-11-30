# PitchFund web app (Angular). Built once, then served as static files by Caddy.
FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM caddy:2-alpine AS run
# Where /api requests go. Read when the container starts, so one image works anywhere.
ENV BACKEND_INTERNAL_URL=http://backend:8000
RUN addgroup -S app && adduser -S app -G app && chown -R app:app /data /config
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist/pitchfund-web/browser /srv
USER app
EXPOSE 3000
# Liveness of the web server itself (not the API): /healthz is answered by Caddy directly.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:3000/healthz || exit 1
