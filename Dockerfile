FROM node:22-bookworm-slim AS node-runtime
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates tini libstdc++6 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=node-runtime /usr/local/bin/node /usr/local/bin/node
COPY --from=node-runtime /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY bb_code ./bb_code
RUN python -m pip install --no-cache-dir . \
    && bcode --cli -- opencode install --prefix /opt/bb-code-opencode \
    && useradd --create-home --uid 10001 bbcode \
    && mkdir /workspace && chown bbcode:bbcode /workspace

ENV BB_CODE_OPENCODE_BIN=/opt/bb-code-opencode/node_modules/.bin/opencode
USER bbcode
WORKDIR /workspace
EXPOSE 8791
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["bcode", "--web", "--host", "0.0.0.0", "--port", "8791", "--no-open", "."]
