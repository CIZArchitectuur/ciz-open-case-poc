#!/usr/bin/env bash
set -euo pipefail

if [[ "$AZURE_KAFKA_SCALING" == always-on ]]; then
  exit 0
fi

app="ciz-$AZURE_ENVIRONMENT-workflow"
for ((attempt = 1; attempt <= 60; attempt++)); do
  if state=$(timeout 30 az containerapp revision list -g "$AZURE_RESOURCE_GROUP" -n "$app" \
    --query '[?properties.active].[properties.runningState,properties.replicas]' -o tsv) && [[ "$state" == $'ScaledToZero\t0' ]]; then
    echo "PASS: $app is scaled to zero"
    exit 0
  fi
  sleep 10
done

echo "::error::$app did not reach zero replicas within the verification window"
exit 1
