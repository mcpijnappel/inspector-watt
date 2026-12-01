# Static files only, so this stage always runs on the build machine's own platform (fast arm64 builds).
FROM --platform=$BUILDPLATFORM docker.io/library/node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run check && npm run build

FROM docker.io/library/nginx:1.28-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
COPY --from=tools pst_flash.py /usr/share/nginx/html/downloads/pst_flash.py
COPY --from=hostsetup setup.sh /usr/share/nginx/html/downloads/setup.sh
COPY --from=hostsetup compose.standalone.yaml /usr/share/nginx/html/downloads/compose.yaml
# The same two for an install without the repository (README): docker run --rm <this image> cat /files/compose.yaml
COPY --from=hostsetup setup.sh /files/setup.sh
COPY --from=hostsetup compose.standalone.yaml /files/compose.yaml
