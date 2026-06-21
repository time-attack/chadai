FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    chromium \
    chromium-driver \
    && rm -rf /var/lib/apt/lists/*

ENV BROWSER_USE_EXECUTABLE_PATH=/usr/bin/chromium
ENV BROWSER_USE_HEADLESS=true
# NOTE: a HUD *cloud* container cannot reach the operator's local, logged-in
# Chrome, so the live Match.com reward path only works when served locally
# (`hud serve env:env`). This image exists so `hud deploy` builds cleanly.

COPY pyproject.toml .
COPY env.py tasks.py ./
COPY chadai/ chadai/
COPY api/ api/

RUN pip install --no-cache-dir -e .

CMD ["python", "env.py"]
