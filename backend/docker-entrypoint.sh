#!/bin/sh
# Container start. One image, three roles (the first argument, default "api"):
#
#   api      apply database migrations, then serve the Flask API with gunicorn
#   worker   the background job runner: reading proposals, the Pitch Coach, the AI Judge,
#            emails and nightly clean-up
#   migrate  apply database migrations and stop (e.g. a one-off task before a release)
#
# Migrations take a PostgreSQL advisory lock (migrations/env.py), so several containers may
# start together safely. RUN_MIGRATIONS=false skips them in the api role.
#
# The same image runs on AWS Lambda unchanged: the AWS Lambda Web Adapter (copied into
# /opt/extensions by the Dockerfile) starts the api role and forwards requests to gunicorn.
set -e
role="${1:-api}"

case "$role" in
  api)
    if [ "${RUN_MIGRATIONS:-true}" = "true" ]; then
      echo "Applying database migrations..."
      alembic upgrade head
    fi
    echo "Starting the PitchFund API on port ${PORT:-8000}"
    # gthread: each worker process serves several requests at once with threads.
    # --keep-alive: longer than the web proxy's idle keep-alive (30 s), so the proxy never
    #   reuses a connection that gunicorn has just closed (which would show as a random 502).
    # The visitor's real address comes from X-Forwarded-For, which the web container sets to
    #   exactly one clean value; Flask's ProxyFix reads it (see app/web/security.py).
    exec gunicorn "app:create_app()" \
      --bind "0.0.0.0:${PORT:-8000}" \
      --worker-class gthread \
      --workers "${WEB_WORKERS:-2}" \
      --threads "${WEB_THREADS:-8}" \
      --timeout "${WEB_TIMEOUT:-90}" \
      --graceful-timeout 30 \
      --keep-alive 75 \
      --access-logfile - \
      --error-logfile -
    ;;
  worker)
    echo "Starting the PitchFund background worker"
    exec python -m app.worker
    ;;
  migrate)
    echo "Applying database migrations..."
    exec alembic upgrade head
    ;;
  *)
    exec "$@"
    ;;
esac
