#!/usr/bin/env bash
set -euo pipefail

variant=${1:-${VARIANT:-v1}}
deployment=${2:-${DEPLOYMENT_NAME:-bonus-service}}
namespace=${3:-${NAMESPACE:-flight-booking}}
timeout=${K8S_WAIT_TIMEOUT:-180s}
scaled_down=false
start=$(date +%s)
script_dir=$(dirname "${BASH_SOURCE[0]}")

finish() {
  local status=$?
  trap - EXIT
  if [[ "$scaled_down" == true ]]; then
    echo "Restoring $deployment after interrupted tests"
    if ! kubectl scale deployment "$deployment" -n "$namespace" --replicas=1 ||
       ! kubectl rollout status deployment/"$deployment" -n "$namespace" --timeout="$timeout"; then
      echo "Failed to restore $deployment" >&2
      status=1
    fi
  fi
  local elapsed=$(( $(date +%s) - start ))
  printf '\nTotal runtime: %02d min %02d seconds\n' "$((elapsed / 60))" "$((elapsed % 60))"
  exit "$status"
}
trap finish EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

selector=$(kubectl get deployment "$deployment" -n "$namespace" -o json | python3 -c '
import json, sys
labels = json.load(sys.stdin)["spec"]["selector"]["matchLabels"]
if not labels:
    raise SystemExit("Deployment must have nonempty matchLabels")
print(",".join(f"{key}={value}" for key, value in sorted(labels.items())))
')

run_folder() {
  local folder=$1
  local args=(
    --delay-request=100
    --folder "$folder"
    --environment "$variant/postman/environment.json"
    --export-environment "$variant/postman/environment.json"
  )
  if [[ -n ${BASE_URL:-} ]]; then
    args+=(--env-var "baseUrl=$BASE_URL")
  fi
  newman run "$variant/postman/collection.json" "${args[@]}"
}

step() {
  local number=$1
  if (( number % 2 == 1 )); then
    echo "=== Step $number: stop $deployment ==="
    scaled_down=true
    kubectl scale deployment "$deployment" -n "$namespace" --replicas=0
    kubectl wait --for=delete pods -n "$namespace" -l "$selector" --timeout="$timeout"
  else
    echo "=== Step $number: restore $deployment ==="
    kubectl scale deployment "$deployment" -n "$namespace" --replicas=1
    kubectl rollout status deployment/"$deployment" -n "$namespace" --timeout="$timeout"
    scaled_down=false
    # Pod readiness does not guarantee EndpointSlice/kube-proxy propagation or
    # that Gateway has completed its Circuit Breaker recovery probe.
    python3 "$script_dir/wait-for-bonus.py" "$variant/postman/environment.json"
  fi
  run_folder "step$number"
  echo "=== Step $number completed ==="
}

kubectl rollout status deployment/"$deployment" -n "$namespace" --timeout="$timeout"
run_folder success
for number in 1 2 3 4; do
  step "$number"
done
