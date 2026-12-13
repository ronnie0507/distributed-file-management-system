FROM golang:1.24-alpine AS build
ARG MINIO_RELEASE=RELEASE.2025-10-15T17-29-55Z
RUN CGO_ENABLED=0 go install github.com/minio/minio@${MINIO_RELEASE}

FROM alpine:3.23
RUN addgroup -S -g 10001 minio && adduser -S -u 10001 -G minio minio \
    && mkdir -p /data && chown minio:minio /data
COPY --from=build /go/bin/minio /usr/local/bin/minio
USER minio
EXPOSE 9000
ENTRYPOINT ["/usr/local/bin/minio"]
