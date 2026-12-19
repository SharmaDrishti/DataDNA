FROM node:22-bookworm-slim AS build
WORKDIR /console
COPY package*.json ./
RUN npm ci --no-audit
COPY . ./
RUN npm run build
FROM nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /console/dist /usr/share/nginx/html
