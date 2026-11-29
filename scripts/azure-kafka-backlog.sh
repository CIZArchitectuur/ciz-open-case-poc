#!/usr/bin/env bash
set -euo pipefail

job="ciz-kafka-check-$GITHUB_RUN_ID"
params=$(mktemp "$RUNNER_TEMP/kafka-backlog-params.XXXXXX")
trap 'unlink "$params"; az containerapp job delete -g "$AZURE_RESOURCE_GROUP" -n "$job" --yes --output none' EXIT
python3 - "$params" <<'PY'
import json
import os
import sys
from pathlib import Path

Path(sys.argv[1]).write_text(json.dumps({
    '$schema': 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#',
    'contentVersion': '1.0.0.0',
    'parameters': {'postgresAdminPassword': {'value': os.environ['POSTGRES_ADMIN_PASSWORD']}},
}))
PY
az deployment group create -g "$AZURE_RESOURCE_GROUP" -n "kafka-backlog-$GITHUB_RUN_ID" \
  --template-file infra/kafka-backlog-diagnostics.bicep --parameters "@$params" "jobName=$job" --output none
execution=$(az containerapp job start -g "$AZURE_RESOURCE_GROUP" -n "$job" --query name -o tsv)
for ((attempt=0; attempt<30; attempt++)); do
  state=$(az containerapp job execution show -g "$AZURE_RESOURCE_GROUP" -n "$job" \
    --job-execution-name "$execution" --query properties.status -o tsv)
  case "$state" in Succeeded|Failed|Stopped|Degraded) break ;; esac
  sleep 10
done
for container in postgres-check kafka-check; do
  az containerapp job logs show -g "$AZURE_RESOURCE_GROUP" -n "$job" --execution "$execution" \
    --container "$container" --tail 12 --format text | grep -E 'workflow_(pending=|partition |no_committed_offset)|HIGH-WATERMARK|LOW-WATERMARK| [0-9]+ +[0-9]+ +[0-9]+' || true
done
[[ "$state" == Succeeded ]]
