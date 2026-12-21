FROM node:22-alpine AS dependencies
WORKDIR /app
COPY package*.json ./
RUN if [ -f package-lock.json ]; then npm ci; else npm install --no-audit --no-fund; fi \
    && chown -R node:node /app
COPY --chown=node:node tsconfig.json vite.config.ts index.html ./
COPY --chown=node:node public/ public/
COPY --chown=node:node src/ src/
USER node

FROM dependencies AS development
EXPOSE 8080
CMD ["npm", "run", "dev"]

FROM dependencies AS build
RUN npm run build

FROM nginx:1.28-alpine AS production
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist/ /srv/jarvis/
USER 101:101
EXPOSE 8080
ENTRYPOINT ["nginx", "-g", "daemon off;"]
