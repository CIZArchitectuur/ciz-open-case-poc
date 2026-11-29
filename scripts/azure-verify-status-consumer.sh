#!/usr/bin/env bash
set -euo pipefail

az extension add --name log-analytics --allow-preview true --yes --only-show-errors
app="ciz-$AZURE_ENVIRONMENT-status"
workspace=$(timeout 30 az monitor log-analytics workspace show -g "$AZURE_RESOURCE_GROUP" \
  -n "ciz-open-case-$AZURE_ENVIRONMENT-law" --query customerId -o tsv)
query="ContainerAppConsoleLogs_CL
| where TimeGenerated >= datetime($KAFKA_SMOKE_START) and ContainerAppName_s == '$app'
| where Log_s contains 'Mock administrative-support workflow started for batch of '
| summarize batches=count()"

deadline=$((SECONDS + 300))
while (( SECONDS < deadline )); do
  if batches=$(timeout 30 az monitor log-analytics query -w "$workspace" --analytics-query "$query" \
      --query '[0].batches' -o tsv) && [[ "$batches" =~ ^[1-9][0-9]*$ ]]; then
    echo "PASS: $app completed a Kafka batch"
    exit 0
  fi
  sleep 10
done

echo "::error::$app did not report completing a Kafka batch within the verification window"
exit 1
