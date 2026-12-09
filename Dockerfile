# --- REM (reverse-engineer-marketing): a Node CLI that is not on npm, so it
# is cloned at a pinned commit and built here. Ahmed asked for node:22-alpine,
# but the built stage only works if its node binary can run in the Debian
# runtime image: alpine links against musl, bookworm against glibc, so a
# copied alpine node does not start. Same major version, same distro family.
FROM node:22-bookworm-slim AS rem
ARG REM_SHA=5b78198b2578997412853ab0858b10670fa74984
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*
RUN git clone https://github.com/dansugc/reverse-engineer-marketing /opt/rem \
    && cd /opt/rem \
    && git checkout "$REM_SHA" \
    && npm ci \
    && npm run build \
    && npm prune --omit=dev

FROM python:3.11-slim-bookworm
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/seo-agent
# node + the built collector, from the stage above
COPY --from=rem /usr/local/bin/node /usr/local/bin/node
COPY --from=rem /opt/rem /opt/rem
ENV REM_CLI=/opt/rem/dist/cli.js \
    REM_CACHE_DIR=/tmp/rem-cache
COPY requirements.txt .
RUN pip install -r requirements.txt \
    && pip install playwright==1.48.0 \
    && playwright install --with-deps chromium
COPY . .
EXPOSE 8000
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
