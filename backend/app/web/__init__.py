"""The Flask web layer: HTTP in, JSON out. Business rules live in app/services.

    app.py          build_app(): the application factory behind app.create_app()
    routing.py      PFBlueprint: one decorator per endpoint (auth, transaction, validation,
                    response model)
    scope.py        the request's signed-in user and database transaction (RLS context)
    params.py       path and query parameter models
    errors.py       one JSON error format for the whole API
    security.py     CSRF header, body size limit, client address, CORS, request ids, logs
    docs.py         /api/openapi.json and /api/docs (off in production)
    blueprints/     one blueprint per area of the API
"""
