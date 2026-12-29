FROM node:24-alpine AS build
WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ .
RUN npm run build

FROM nginx:1.28-alpine
COPY --from=build /frontend/dist/ /usr/share/nginx/html/
COPY infrastructure/nginx/nginx.conf /etc/nginx/nginx.conf
