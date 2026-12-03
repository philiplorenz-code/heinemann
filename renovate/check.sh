#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

terraform -chdir=terraform fmt -check
terraform -chdir=terraform init -input=false -lockfile=readonly
terraform -chdir=terraform validate -no-color
terraform -chdir=terraform plan -input=false -no-color

image=$(docker build --quiet .)
container=$(docker run --detach --publish 127.0.0.1::80 "$image")
trap 'docker rm --force "$container" >/dev/null' EXIT
address=$(docker port "$container" 80/tcp)
response=$(curl --fail --silent --show-error --retry 5 --retry-connrefused \
  --max-time 3 "http://$address/")
grep -Fq 'statusdienst-ok' <<< "$response"
printf 'HTTP-Smoke-Test erfolgreich (%s)\n' "$address"
