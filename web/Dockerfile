# Stage 1: build the static files. It always runs on the build machine's own CPU
# ($BUILDPLATFORM), even for the arm64 image: the output is plain files, so there is
# no need to run Node under emulation.
FROM --platform=$BUILDPLATFORM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm test && npm run build

# Stage 2: nginx from Alpine's own, current package. (The ready-made nginx images lag behind
# security fixes: Trivy found fixable CRITICAL ones in them.) It runs as user 10001 on port 8080.
FROM alpine:3
RUN apk upgrade --no-cache \
    && apk add --no-cache nginx \
    && adduser -D -H -u 10001 web
COPY nginx.conf /etc/nginx/nginx.conf
COPY --from=build /app/dist /usr/share/nginx/html
USER 10001
EXPOSE 8080
# -e: the error log goes to the screen from the very start (the default path is not writable).
CMD ["nginx", "-e", "/dev/stderr", "-g", "daemon off;"]
