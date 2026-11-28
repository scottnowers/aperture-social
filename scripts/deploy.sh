#!/usr/bin/env bash
set -euo pipefail
# deploy.sh: build and push the two images, run the migration job, then roll
# the images out to the services.
#
# <image-ref> names the API image; the pages' image is the same reference with
# "-api" replaced by "-web". The Terraform module pins both by tag; this rolls
# out new builds of those tags, so Terraform sees no change afterwards.
#
# With --no-build the images are not rebuilt: the ones already pushed under
# those tags are rolled out. Use it to release to a second install the images
# that were just built for, and checked on, the first.
#
# Usage:  deploy.sh [--no-build] <app-project> <api-image-ref> [region] [name]
#   e.g.  deploy.sh my-app-project us-central1-docker.pkg.dev/my-build/containers/aperture-social-api:v1
#         deploy.sh --no-build my-app-project <image-ref> us-central1 second-install

BUILD=1
if [[ "${1:-}" == "--no-build" ]]; then
    BUILD=0
    shift
fi
case "${1:-}" in -h|--help|"") sed -n '3,17p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
PROJECT="$1"
IMAGE="${2:?Usage: deploy.sh [--no-build] <app-project> <image-ref> [region] [name]}"
REGION="${3:-us-central1}"
NAME="${4:-aperture-social}"
DIR="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=scripts/images.sh
. "$DIR/images.sh"
WEB_IMAGE="$(web_image "$IMAGE")"

say() { printf '\n==> %s\n' "$*"; }

if (( BUILD )); then
    say "build and push"
    "$DIR/build-image.sh" "$IMAGE" --push
else
    say "using the images already pushed as $IMAGE and $WEB_IMAGE"
    # Fails here, before anything changes, if either image is missing.
    for image in "$IMAGE" "$WEB_IMAGE"; do
        gcloud artifacts docker images describe "$image" --billing-project="$PROJECT" \
            --format='value(image_summary.digest)'
    done
fi

say "migrate ($NAME)"
gcloud run jobs update "$NAME-db-bootstrap" --project="$PROJECT" --region="$REGION" --image="$IMAGE" --quiet >/dev/null
gcloud run jobs update "$NAME-db-migrate" --project="$PROJECT" --region="$REGION" --image="$IMAGE" --quiet >/dev/null
gcloud run jobs execute "$NAME-db-migrate" --project="$PROJECT" --region="$REGION" --wait

say "roll out ($NAME)"
# The API before the pages that call it.
for service in worker api; do
    gcloud run deploy "$NAME-$service-$REGION" --project="$PROJECT" --region="$REGION" --image="$IMAGE" --quiet
done
gcloud run deploy "$NAME-app-$REGION" --project="$PROJECT" --region="$REGION" --image="$WEB_IMAGE" --quiet
# The agents and short-link services exist only on installs that set their hostnames.
for optional in agents go; do
    if gcloud run services describe "$NAME-$optional-$REGION" --project="$PROJECT" --region="$REGION" \
        --format='value(metadata.name)' >/dev/null 2>&1; then
        gcloud run deploy "$NAME-$optional-$REGION" --project="$PROJECT" --region="$REGION" --image="$IMAGE" --quiet
    fi
done
