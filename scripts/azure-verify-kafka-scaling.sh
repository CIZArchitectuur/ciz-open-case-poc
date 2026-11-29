#!/usr/bin/env bash
set -euo pipefail

wait_for_replica_state() {
  local app="ciz-$AZURE_ENVIRONMENT-$1" expected=$2 state
  local deadline=$((SECONDS + 600))
  while (( SECONDS < deadline )); do
    if state=$(timeout 30 az containerapp revision list -g "$AZURE_RESOURCE_GROUP" -n "$app" \
        --query '[?properties.active].[properties.runningState,properties.replicas]' -o tsv) && [[ "$state" == "$expected" ]]; then
      echo "PASS: $app reached $expected"
      return 0
    fi
    sleep 10
  done
  echo "::error::$app did not reach $expected within the verification window"
  return 1
}

if [[ "${1:-}" == bas-active ]]; then
  wait_for_replica_state bas $'RunningAtMaxScale\t1'
  exit 0
fi

if [[ "$AZURE_KAFKA_SCALING" != always-on ]]; then
  wait_for_replica_state workflow $'ScaledToZero\t0'
fi
if [[ "$AZURE_KAFKA_SCALING" == all ]]; then
  wait_for_replica_state bas $'ScaledToZero\t0'
  wait_for_replica_state status $'ScaledToZero\t0'
fi
