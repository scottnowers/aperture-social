#!/usr/bin/env bash
set -euo pipefail
# build-image.sh: build the two images, and optionally push them.
#
#   apps/api  the API and worker   <api-image-ref>
#   apps/web  the pages            the same ref with "-api" replaced by "-web"
#
# Dependencies come from PyPI and npm, at the versions and hashes in each
# lockfile.
#
# Usage:  build-image.sh <api-image-ref> [--push]
#   e.g.  build-image.sh us-central1-docker.pkg.dev/my-build/containers/aperture-social-api:v1 --push

case "${1:-}" in -h|--help|"") sed -n '3,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
IMAGE="$1"
PUSH="${2:-}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=scripts/images.sh
. "$ROOT/scripts/images.sh"
WEB_IMAGE="$(web_image "$IMAGE")"
# Stamped into both images and shown in the app's footer.
COMMIT="$(git -C "$ROOT" rev-parse --short=7 HEAD)"
[[ -z "$(git -C "$ROOT" status --porcelain)" ]] || COMMIT="$COMMIT-dirty"
STAMP=(--build-arg "BUILD_COMMIT=$COMMIT" --build-arg "BUILD_TIME=$(date -u '+%Y-%m-%d %H:%M UTC')")

docker build --platform linux/amd64 "${STAMP[@]}" -t "$IMAGE" "$ROOT/apps/api"
docker build --platform linux/amd64 "${STAMP[@]}" -t "$WEB_IMAGE" "$ROOT/apps/web"

if [[ "$PUSH" == "--push" ]]; then
    docker push "$IMAGE"
    docker push "$WEB_IMAGE"
fi
