FROM node:24-slim

ENV PATH=/app/node_modules/.bin:$PATH \
    npm_config_update_notifier=false \
    npm_config_fund=false

# node_modules sits in /app, one level above the bind-mounted /app/frontend, so the
# mount never needs a node_modules directory on the host. Node and TypeScript find it by walking up.
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
