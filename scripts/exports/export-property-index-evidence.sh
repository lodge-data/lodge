#!/usr/bin/env bash
# Export an atomically published detached property-index evidence set.
set -euo pipefail
umask 077

if [[ $# -lt 5 ]]; then
  echo "usage: $0 OUTPUT_DIR TENANT_ID PROJECT_ID PROJECT_BRANCH_ID PARENT_RUN_ID [PARENT_RUN_ID ...]" >&2
  exit 2
fi
: "${LODGE_DATABASE_URL:?set LODGE_DATABASE_URL}"

evidence_dir=$1
shift
if [[ -e $evidence_dir ]]; then
  echo "evidence output already exists: $evidence_dir" >&2
  exit 2
fi
tenant_id=$1
project_id=$2
project_branch_id=$3
shift 3
for scope_id in "$tenant_id" "$project_id"; do
  if [[ ! $scope_id =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
    echo "invalid tenant/project UUID: $scope_id" >&2
    exit 2
  fi
done
if [[ $project_branch_id == "-" || $project_branch_id == "main" ]]; then
  project_branch_id=""
elif [[ ! $project_branch_id =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
  echo "invalid project branch UUID (use - for Main): $project_branch_id" >&2
  exit 2
fi
parent_ids=()
for parent_id in "$@"; do
  if [[ ! $parent_id =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
    echo "invalid parent run UUID: $parent_id" >&2
    exit 2
  fi
  parent_ids+=("$parent_id")
done
parent_array=$(IFS=,; printf '%s' "${parent_ids[*]}")
script_dir=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
repo_root=$(git -C "$script_dir/../.." rev-parse --show-toplevel)

missing_parents=$(psql --dbname="$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 -At \
  -v parent_array="$parent_array" -v tenant_id="$tenant_id" \
  -v project_id="$project_id" -v project_branch_id="$project_branch_id" <<'SQL'
WITH requested(parent_run_id) AS (
    SELECT unnest(string_to_array(:'parent_array', ',')::uuid[])
), scoped(parent_run_id) AS (
    SELECT requested.parent_run_id
    FROM requested
    JOIN tabular_ontology_materialization_runs parent
      ON parent.id = requested.parent_run_id
    JOIN tabular_ontology_property_index_runs child
      ON child.materialization_run_id = parent.id
     AND child.tenant_id = :'tenant_id'::uuid
     AND child.project_id = :'project_id'::uuid
     AND child.project_branch_id IS NOT DISTINCT FROM NULLIF(:'project_branch_id', '')::uuid
    JOIN tabular_ontology_mappings mapping
      ON mapping.id = child.mapping_id
     AND mapping.tenant_id = child.tenant_id
     AND mapping.project_id = child.project_id
     AND mapping.project_branch_id IS NOT DISTINCT FROM child.project_branch_id
    WHERE parent.tenant_id = :'tenant_id'::uuid
      AND parent.project_id = :'project_id'::uuid
      AND parent.project_branch_id IS NOT DISTINCT FROM NULLIF(:'project_branch_id', '')::uuid
)
SELECT coalesce(string_agg(requested.parent_run_id::text, ',' ORDER BY requested.parent_run_id), '')
FROM requested
WHERE NOT EXISTS (
    SELECT 1 FROM scoped WHERE scoped.parent_run_id = requested.parent_run_id
);
SQL
)
if [[ -n $missing_parents ]]; then
  echo "no property-index child row for parent run(s): $missing_parents" >&2
  exit 3
fi

evidence_parent=$(dirname "$evidence_dir")
evidence_name=$(basename "$evidence_dir")
lock_dir="${evidence_dir}.lock"
if ! mkdir -m 700 -- "$lock_dir"; then
  echo "evidence export already in progress: $evidence_dir" >&2
  exit 2
fi
if [[ -e $evidence_dir ]]; then
  rmdir -- "$lock_dir"
  echo "evidence output already exists: $evidence_dir" >&2
  exit 2
fi
tmp_dir=""
cleanup() {
  if [[ -n $tmp_dir ]]; then
    rm -rf -- "$tmp_dir"
  fi
  rmdir -- "$lock_dir" 2>/dev/null || true
}
trap cleanup EXIT
tmp_dir=$(mktemp -d "$evidence_parent/.${evidence_name}.tmp.XXXXXX")

psql --dbname="$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
  -v parent_array="$parent_array" -v tenant_id="$tenant_id" \
  -v project_id="$project_id" -v project_branch_id="$project_branch_id" \
  -o "$tmp_dir/property_index_runs.csv" <<'SQL'
SELECT child.id child_run_id,child.materialization_run_id parent_run_id,
       child.mapping_id,child.project_id,child.tenant_id,child.project_branch_id,
       child.status,child.stage,child.rows_processed,child.rows_total,
       child.work_units_done,child.work_units_total,child.cursor_entity_id,
       child.dispatch_count,child.attempt_count,child.failure_kind,child.error,
       child.created_at,child.first_claimed_at,child.heartbeat_at,child.progress_at,
       child.active_stage_started_at,child.active_stage_heartbeat_at,
       child.cancel_requested_at,child.completed_at,child.telemetry
FROM tabular_ontology_property_index_runs child
JOIN tabular_ontology_materialization_runs parent
  ON parent.id = child.materialization_run_id
JOIN tabular_ontology_mappings mapping
  ON mapping.id = child.mapping_id
WHERE child.materialization_run_id = ANY(string_to_array(:'parent_array', ',')::uuid[])
  AND child.tenant_id = :'tenant_id'::uuid
  AND child.project_id = :'project_id'::uuid
  AND child.project_branch_id IS NOT DISTINCT FROM NULLIF(:'project_branch_id', '')::uuid
  AND parent.tenant_id = :'tenant_id'::uuid
  AND parent.project_id = :'project_id'::uuid
  AND parent.project_branch_id IS NOT DISTINCT FROM NULLIF(:'project_branch_id', '')::uuid
  AND mapping.tenant_id = child.tenant_id
  AND mapping.project_id = child.project_id
  AND mapping.project_branch_id IS NOT DISTINCT FROM child.project_branch_id
ORDER BY child.created_at,child.id;
SQL
for parent_id in "${parent_ids[@]}"; do
  if ! awk -F, -v wanted="$parent_id" '
    NR > 1 {
      value = $2
      sub(/^"/, "", value)
      sub(/"$/, "", value)
      if (value == wanted) found = 1
    }
    END { exit found ? 0 : 1 }
  ' "$tmp_dir/property_index_runs.csv"; then
    echo "exported CSV has no property-index child for parent run: $parent_id" >&2
    exit 3
  fi
done
awk -F, '
  NR > 1 {
    child = $1
    parent = $2
    sub(/^"/, "", child)
    sub(/"$/, "", child)
    sub(/^"/, "", parent)
    sub(/"$/, "", parent)
    print child "\t" parent
  }
' "$tmp_dir/property_index_runs.csv" \
  | sort -u \
  | jq -R 'split("\t") | {child_run: .[0], parent_run: .[1]}' \
  | jq -s . >"$tmp_dir/expected_run_pairs.json"

prometheus_status="unavailable"
if [[ -n ${LODGE_PROMETHEUS_URL:-} ]]; then
  prometheus_status="available"
  start=${LODGE_EVIDENCE_START_EPOCH:-$(date -v-6H +%s 2>/dev/null || date -d '6 hours ago' +%s)}
  end=${LODGE_EVIDENCE_END_EPOCH:-$(date +%s)}
  parent_regex=${parent_array//,/|}

  fetch_metric() {
    local query=$1
    local output=$2
    local requirement=$3
    local missing_pairs
    curl --fail --silent --show-error --get \
      --url "$LODGE_PROMETHEUS_URL/api/v1/query_range" \
      --data-urlencode "query=$query" --data-urlencode "start=$start" \
      --data-urlencode "end=$end" --data-urlencode "step=15" >"$output"
    if ! jq -e '
      .status == "success"
      and (.data | type == "object")
      and .data.resultType == "matrix"
      and (.data.result | type == "array")
      and all(.data.result[];
        (type == "object")
        and (.metric | type == "object")
        and (.values | type == "array")
        and (.values | length > 0)
        and all(.values[]; (type == "array") and length == 2)
      )
    ' \
      "$output" >/dev/null; then
      echo "Prometheus returned no valid evidence for $(basename "$output")" >&2
      return 1
    fi
    missing_pairs=$(jq -c --slurpfile expected "$tmp_dir/expected_run_pairs.json" '
      [
        $expected[0][] as $pair
        | select(
            any(.data.result[];
              .metric.parent_run == $pair.parent_run
              and .metric.child_run == $pair.child_run
            )
            | not
          )
        | $pair
      ]
    ' "$output")
    if [[ $missing_pairs != '[]' ]]; then
      if [[ $requirement == required ]]; then
        echo "Prometheus evidence is missing required run labels for $(basename "$output"): $missing_pairs" >&2
        return 1
      fi
      jq -n \
        --arg metric "$(basename "$output")" \
        --argjson missing_run_pairs "$missing_pairs" \
        '{status:"unavailable",metric:$metric,missing_run_pairs:$missing_run_pairs}' \
        >"${output%.json}_unavailable.json"
    fi
  }
  for metric in seconds cpu_seconds calls items pages attempted_items attempted_pages process_rss_megabytes db_calls db_seconds; do
    query="max without(instance,replica,job,status) (lodge_materialization_property_index_stage_${metric}{parent_run=~\"$parent_regex\"})"
    fetch_metric "$query" "$tmp_dir/prometheus_property_index_${metric}.json" required
  done
  query="max without(instance,replica,job,status) (lodge_materialization_property_index_stage_failed_calls{parent_run=~\"$parent_regex\"})"
  fetch_metric "$query" "$tmp_dir/prometheus_property_index_failed_calls.json" optional
  for metric in rows lifecycle_count timestamp_seconds publication_failures; do
    query="max without(instance,replica,job,status) (lodge_materialization_property_index_${metric}{parent_run=~\"$parent_regex\"})"
    fetch_metric "$query" "$tmp_dir/prometheus_property_index_${metric}.json" required
  done
  query="max without(instance,replica,job,status) (lodge_materialization_property_index_active{parent_run=~\"$parent_regex\"})"
  fetch_metric "$query" "$tmp_dir/prometheus_property_index_active.json" optional
  query="max without(instance,replica,job) (lodge_materialization_property_index_status{parent_run=~\"$parent_regex\"})"
  fetch_metric "$query" "$tmp_dir/prometheus_property_index_status.json" required
else
  jq -n '{status:"unavailable",reason:"LODGE_PROMETHEUS_URL is not configured"}' \
    >"$tmp_dir/prometheus_unavailable.json"
fi

jq -n \
  --arg exported_at "$(date -u +%FT%TZ)" \
  --arg git_revision "$(git -C "$repo_root" rev-parse HEAD)" \
  --arg prometheus_status "$prometheus_status" \
  --arg checksum_manifest "SHA256SUMS" \
  --argjson parent_run_ids "$(printf '%s\n' "${parent_ids[@]}" | jq -R . | jq -s .)" \
  '{exported_at:$exported_at,git_revision:$git_revision,prometheus_status:$prometheus_status,parent_run_ids:$parent_run_ids,checksum_manifest:$checksum_manifest}' \
  >"$tmp_dir/complete.json"
if command -v sha256sum >/dev/null 2>&1; then
  (cd "$tmp_dir" && sha256sum ./* >SHA256SUMS)
else
  (cd "$tmp_dir" && shasum -a 256 ./* >SHA256SUMS)
fi
mv -- "$tmp_dir" "$evidence_dir"
rmdir -- "$lock_dir"
trap - EXIT
