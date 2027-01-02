# Stage 1: build the static files. It always runs on the build machine's own CPU
# ($BUILDPLATFORM), even for the arm64 image: the output is plain files, so there is
# no need to run Node under emulation.
FROM --platform=$BUILDPLATFORM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm test && npm run build

# Stage 2: nginx that runs as a normal user (uid 101) on port 8080.
FROM nginxinc/nginx-unprivileged:1.28-alpine
# The base image is rebuilt rarely, so it can lag behind security fixes (Trivy found fixable
# CRITICAL ones in nginx, openssl and brotli). Install the current patched packages, then
# go back to the unprivileged user.
USER root
RUN apk upgrade --no-cache
USER 101
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
