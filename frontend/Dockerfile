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
