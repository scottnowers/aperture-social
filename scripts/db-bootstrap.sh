#!/usr/bin/env bash
set -euo pipefail
# db-bootstrap.sh: one-time database grants for an install. Safe to run again.
#
# A new database belongs to Cloud SQL's built-in postgres user, and only that
# user can hand out rights on it. This script:
#   1. sets a random throwaway password on postgres
#   2. passes it to the bootstrap job through a Secret Manager version
#   3. runs the job, which grants the DBA and runtime identities their rights
#   4. destroys the secret version and scrambles the postgres password again
# Step 4 runs even if an earlier step fails. Nothing is left that can log in
# with a password; the app only ever uses IAM authentication.
#
# Usage:  db-bootstrap.sh <app-project> <db-project> <instance> [region] [name]
#   e.g.  db-bootstrap.sh my-app-project my-data-project aperture-social-pg-us-central1

case "${1:-}" in -h|--help|"") sed -n '3,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;; esac
APP_PROJECT="$1"
DB_PROJECT="$2"
INSTANCE="$3"
REGION="${4:-us-central1}"
NAME="${5:-aperture-social}"
SECRET="$NAME-db-bootstrap"
JOB="$NAME-db-bootstrap"
USERS_API="https://sqladmin.googleapis.com/v1/projects/$DB_PROJECT/instances/$INSTANCE/users?name=postgres"

say() { printf '\n==> %s\n' "$*"; }

set_postgres_password() {  # password on stdin; neither it nor the access token is in a command line
    local op
    op="$(python3 -c 'import json,sys; print(json.dumps({"name":"postgres","password":sys.stdin.read()}))' \
        | curl -sS --fail-with-body -X PUT "$USERS_API" \
            -H @<(printf 'Authorization: Bearer %s\n' "$(gcloud auth print-access-token)") \
            -H "X-Goog-User-Project: $DB_PROJECT" \
            -H "Content-Type: application/json" -d @- \
        | python3 -c 'import json,sys; print(json.load(sys.stdin)["name"])')"
    gcloud sql operations wait "$op" --project="$DB_PROJECT" --quiet >/dev/null
}

random_password() { python3 -c 'import secrets; print(secrets.token_urlsafe(32), end="")'; }

VERSION=""
cleanup() {
    say "cleaning up"
    if [[ -n "$VERSION" ]]; then
        gcloud secrets versions destroy "$VERSION" --secret="$SECRET" --project="$APP_PROJECT" --quiet >/dev/null \
            && echo "    secret version $VERSION destroyed"
    fi
    random_password | set_postgres_password && echo "    postgres password scrambled"
}
trap cleanup EXIT

say "setting a throwaway postgres password"
PASSWORD="$(random_password)"
printf '%s' "$PASSWORD" | set_postgres_password

say "handing it to the bootstrap job"
VERSION="$(printf '%s' "$PASSWORD" | gcloud secrets versions add "$SECRET" --project="$APP_PROJECT" --data-file=- --format='value(name)')"
VERSION="${VERSION##*/}"
unset PASSWORD

say "running $JOB"
gcloud run jobs execute "$JOB" --project="$APP_PROJECT" --region="$REGION" --wait
