FROM --platform=$BUILDPLATFORM node:22-bookworm-slim AS ui
WORKDIR /build/frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/cjt-0627/ecourse@sha256:27df297f83ff15aed2f34e7fff12b320f716b3c0f3ad5e6500a9a48b45938081
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer libreoffice-impress libreoffice-calc fonts-noto-cjk && rm -rf /var/lib/apt/lists/*
RUN uv pip install --python /app/.venv/bin/python "webauthn==3.1.0"
ENV ECOURSE_SOFFICE_PATH=/usr/bin/soffice
COPY src/ /app/src/
COPY --from=ui /build/src/ecourse/web/static/ui /app/src/ecourse/web/static/ui

# Remove the legacy launcher inherited from the pinned base image.
RUN rm -f /app/src/ecourse/managed_browser.py
