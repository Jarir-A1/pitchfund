"""Run the background worker on its own:  uv run python -m app.worker  (app/worker/process.py)"""

from __future__ import annotations

from app.worker.process import main

if __name__ == "__main__":
    main()
