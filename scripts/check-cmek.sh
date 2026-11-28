#!/usr/bin/env bash
set -euo pipefail
# check-cmek.sh: fail if any data store in the Terraform module is not on a
# customer-managed key: Secret Manager secrets, Cloud SQL instances, Cloud
# Storage buckets, and (if ever added) Pub/Sub topics and BigQuery datasets.
# Usage:  check-cmek.sh

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
FAIL=0

# Print each resource block of a type as one line: "<file>:<name>:<body>".
blocks() {
    local type="$1"
    find terraform -name '*.tf' -not -path '*/.terraform/*' -print0 | xargs -0 awk -v t="$type" '
        $0 ~ "^resource \"" t "\"" { inb=1; depth=0; name=$3; body="" }
        inb {
            body = body " " $0
            depth += gsub(/\{/, "{"); depth -= gsub(/\}/, "}")
            if (depth == 0 && body ~ /\}/) { print FILENAME ":" name ":" body; inb=0 }
        }'
}

require() {  # $1 = resource type, $2 = text that must appear in its block
    local line
    while IFS= read -r line; do
        [[ -z "$line" ]] && continue
        if [[ "$line" != *"$2"* ]]; then
            local file="${line%%:*}" rest="${line#*:}"
            echo "  ✗ ${file}: $1 ${rest%%:*} has no ${2}"
            FAIL=1
        fi
    done < <(blocks "$1")
}

require google_secret_manager_secret customer_managed_encryption
require google_sql_database_instance encryption_key_name
require google_storage_bucket default_kms_key_name
require google_pubsub_topic kms_key_name
require google_bigquery_dataset default_encryption_configuration

# The instance takes its key from a variable; the module must pass one.
if ! grep -q 'encryption_key_name *= *local.keys.database' terraform/modules/aperture-social/data.tf; then
    echo "  ✗ terraform/modules/aperture-social/data.tf: the database module is not given a key"
    FAIL=1
fi

if (( FAIL )); then
    echo "check-cmek: failed" >&2
    exit 1
fi
echo "  check-cmek: every Secret Manager, Cloud SQL and Cloud Storage resource uses a customer-managed key"
