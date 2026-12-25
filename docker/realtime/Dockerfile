FROM node:25-alpine

WORKDIR /app

RUN apk upgrade --no-cache

COPY services/realtime/package.json services/realtime/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts

COPY services/realtime/src ./src

# npm is build tooling, not part of this service's runtime. Removing it also
# removes npm's transitive package-management surface from the production image.
RUN rm -rf /usr/local/lib/node_modules/npm \
    && rm -f /usr/local/bin/npm /usr/local/bin/npx

USER node

EXPOSE 1234

CMD ["node", "src/server.js"]
