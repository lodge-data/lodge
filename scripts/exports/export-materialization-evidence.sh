#!/usr/bin/env bash
# Export immutable run, PostgreSQL, Prometheus, and Azure evidence for a
# materialization experiment. Inputs are explicit; output is never truncated.
set -euo pipefail
umask 077

if [[ $# -lt 2 ]]; then
  echo "usage: $0 OUTPUT_DIR RUN_ID [RUN_ID ...]" >&2
  exit 2
fi
: "${LODGE_DATABASE_URL:?set LODGE_DATABASE_URL}"

snapshot_phase=${LODGE_EVIDENCE_PHASE:-terminal}
case "$snapshot_phase" in
  baseline|terminal|post_reclaim) ;;
  *) echo "LODGE_EVIDENCE_PHASE must be baseline, terminal, or post_reclaim" >&2; exit 2 ;;
esac

evidence_dir=$1
shift
if [[ -e $evidence_dir ]]; then
  echo "evidence output already exists: $evidence_dir" >&2
  exit 2
fi
run_ids=()
for run_id in "$@"; do
  if [[ ! $run_id =~ ^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$ ]]; then
    echo "invalid run UUID: $run_id" >&2
    exit 2
  fi
  run_ids+=("$run_id")
done
mkdir -m 700 "$evidence_dir"
run_array=$(IFS=,; printf '%s' "${run_ids[*]}")

if [[ -n ${LODGE_PROMETHEUS_URL:-} ]]; then
  prometheus_status=available
  prometheus_available=true
else
  prometheus_status=unavailable
  prometheus_available=false
fi
if [[ -n ${LODGE_AZURE_RESOURCE_ID:-} || ${LODGE_EVIDENCE_AZURE_QUERY_STORE:-0} == 1 ]]; then
  azure_status=available
  azure_available=true
else
  azure_status=unavailable
  azure_available=false
fi

manifest_tmp="$evidence_dir/.manifest.json.tmp"
jq -n \
  --arg exported_at "$(date -u +%FT%TZ)" \
  --arg git_revision "$(git rev-parse HEAD)" \
  --arg git_status "$(git status --porcelain=v1)" \
  --arg image "${LODGE_EVIDENCE_IMAGE:-unknown}" \
  --arg schema "$(git rev-parse HEAD:backend/migrations 2>/dev/null || true)" \
  --arg config "${LODGE_EVIDENCE_CONFIG:-unknown}" \
  --arg snapshot_phase "$snapshot_phase" \
  --arg prometheus_status "$prometheus_status" \
  --arg azure_status "$azure_status" \
  --argjson prometheus_available "$prometheus_available" \
  --argjson azure_available "$azure_available" \
  --argjson run_ids "$(printf '%s\n' "${run_ids[@]}" | jq -R . | jq -s .)" \
  '{exported_at:$exported_at,git_revision:$git_revision,git_status:$git_status,
    image:$image,migration_tree:$schema,config:$config,
    snapshot_phase:$snapshot_phase,run_ids:$run_ids,
    prometheus_status:$prometheus_status,azure_status:$azure_status,
    prometheus_available:$prometheus_available,azure_available:$azure_available}' \
  >"$manifest_tmp"
mv "$manifest_tmp" "$evidence_dir/manifest.json"

# Keep the output diagnosable if a later query, API call, or export process
# fails. The marker is atomically replaced only after every requested export
# succeeds.
completion_tmp="$evidence_dir/.complete.json.tmp"
jq -n --arg exported_at "$(date -u +%FT%TZ)" --arg snapshot_phase "$snapshot_phase" \
  --arg prometheus_status "$prometheus_status" --arg azure_status "$azure_status" \
  --argjson prometheus_available "$prometheus_available" \
  --argjson azure_available "$azure_available" \
  '{exported_at:$exported_at,snapshot_phase:$snapshot_phase,
    prometheus_status:$prometheus_status,azure_status:$azure_status,
    prometheus_available:$prometheus_available,azure_available:$azure_available,
    complete:false}' \
  >"$completion_tmp"
mv "$completion_tmp" "$evidence_dir/complete.json"

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv -o "$evidence_dir/runs.csv" <<SQL
SELECT id,status,created_at,first_claimed_at,completed_at,dispatch_count,
       attempt_count,row_count,entity_count,relationship_count,failed_row_count,
       stage,active_stage_started_at,active_stage_heartbeat_at,
       rows_processed,rows_total,error,execution_options->'stage_timings' AS stage_timings
       ,execution_options->'profile_consolidation_cursor' AS profile_consolidation_cursor
       ,execution_options->'profile_consolidation_progress' AS profile_consolidation_progress
       ,execution_options->'profile_consolidation_result' AS profile_consolidation_result
FROM tabular_ontology_materialization_runs
WHERE id = ANY(string_to_array('$run_array', ',')::uuid[])
ORDER BY created_at;
SQL

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
  -o "$evidence_dir/profile_progress.csv" <<SQL
SELECT id run_id,
       execution_options->'profile_consolidation_cursor' AS profile_consolidation_cursor,
       execution_options->'profile_consolidation_progress' AS profile_consolidation_progress,
       execution_options->'profile_consolidation_result' AS profile_consolidation_result
FROM tabular_ontology_materialization_runs
WHERE id = ANY(string_to_array('$run_array', ',')::uuid[])
ORDER BY created_at;
SQL

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv -o "$evidence_dir/scratch_and_cursor.csv" <<SQL
WITH selected AS (SELECT unnest(string_to_array('$run_array', ',')::uuid[]) run_id),
scratch AS (
  SELECT run_id,generation,'entities' kind,count(*) rows FROM tabular_materialization_run_entities GROUP BY 1,2
  UNION ALL SELECT run_id,generation,'keys',count(*) FROM tabular_materialization_run_keys GROUP BY 1,2
  UNION ALL SELECT run_id,generation,'deferred_edges',count(*) FROM tabular_materialization_run_deferred_edges GROUP BY 1,2
)
SELECT selected.run_id,scratch.generation,scratch.kind,coalesce(scratch.rows,0) rows,
       (cursor.run_id IS NOT NULL) cursor_present
FROM selected LEFT JOIN scratch USING (run_id)
LEFT JOIN tabular_materialization_run_cursors cursor ON cursor.run_id=selected.run_id
ORDER BY 1,2,3;
SQL

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
  -v snapshot_phase="$snapshot_phase" \
  -o "$evidence_dir/aggregate_database_stats.csv" <<'SQL'
SELECT :'snapshot_phase' snapshot_phase,clock_timestamp() sampled_at,
       'database_cluster_aggregate' scope,row_to_json(s) payload
FROM pg_stat_database s WHERE datname=current_database()
UNION ALL SELECT :'snapshot_phase',clock_timestamp(),'wal_cluster_aggregate',row_to_json(s) FROM pg_stat_wal s
UNION ALL SELECT :'snapshot_phase',clock_timestamp(),'bgwriter_cluster_aggregate',row_to_json(s) FROM pg_stat_bgwriter s
UNION ALL SELECT :'snapshot_phase',clock_timestamp(),'checkpointer_cluster_aggregate',row_to_json(s) FROM pg_stat_checkpointer s;
SQL

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
  -v snapshot_phase="$snapshot_phase" \
  -o "$evidence_dir/aggregate_materialization_relations.csv" <<'SQL'
SELECT :'snapshot_phase' snapshot_phase,clock_timestamp() sampled_at,
       relname,n_live_tup,n_dead_tup,n_tup_ins,n_tup_upd,n_tup_del,
       pg_total_relation_size(relid) total_bytes
FROM pg_stat_user_tables
WHERE relname IN ('entity_tabular_contributions','entity_timeseries_property_refs',
 'ontology_relationship_contributions','entity_identifier_claims','ontology_property_values',
 'entity_relationships','project_branch_changes','entity_search_terms',
 'tabular_relationship_assertions','tabular_materialization_run_entities',
 'tabular_materialization_run_keys','tabular_materialization_run_deferred_edges')
ORDER BY total_bytes DESC;
SQL

pg_stat_io_available=$(psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 -Atqc \
  "SELECT to_regclass('pg_catalog.pg_stat_io') IS NOT NULL")
if [[ $pg_stat_io_available == t ]]; then
  psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
    -v snapshot_phase="$snapshot_phase" \
    -o "$evidence_dir/aggregate_io_stats.csv" <<'SQL'
SELECT :'snapshot_phase' snapshot_phase,clock_timestamp() sampled_at,
       'pg_stat_io' scope,row_to_json(s) payload
FROM pg_catalog.pg_stat_io s;
SQL
else
  printf 'snapshot_phase,sampled_at,scope,status\n%s,%s,pg_stat_io,unavailable\n' \
    "$snapshot_phase" "$(date -u +%FT%TZ)" >"$evidence_dir/aggregate_io_stats.csv"
fi

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv -o "$evidence_dir/correctness.csv" <<SQL
WITH runs AS (
 SELECT id,mapping_id,datatable_id,project_id,tenant_id,project_branch_id
 FROM tabular_ontology_materialization_runs
 WHERE id=ANY(string_to_array('$run_array', ',')::uuid[])
)
SELECT runs.id run_id,'entity_contributions' check_name,count(*) total,
       count(DISTINCT contribution.row_key) distinct_keys,
       count(*)-count(DISTINCT contribution.row_key) duplicates
FROM runs JOIN entity_tabular_contributions contribution
 ON contribution.materialization_run_id=runs.id
 AND contribution.mapping_id=runs.mapping_id
 AND contribution.project_id=runs.project_id
 AND contribution.tenant_id IS NOT DISTINCT FROM runs.tenant_id
 AND contribution.project_branch_id IS NOT DISTINCT FROM runs.project_branch_id
 AND contribution.relationship_id IS NULL
GROUP BY runs.id
UNION ALL
SELECT runs.id,'relationship_contributions',count(*),
       count(DISTINCT contribution.relationship_key),
       count(*)-count(DISTINCT contribution.relationship_key)
FROM runs JOIN entity_tabular_contributions contribution
 ON contribution.materialization_run_id=runs.id
 AND contribution.mapping_id=runs.mapping_id
 AND contribution.project_id=runs.project_id
 AND contribution.tenant_id IS NOT DISTINCT FROM runs.tenant_id
 AND contribution.project_branch_id IS NOT DISTINCT FROM runs.project_branch_id
 AND contribution.relationship_id IS NOT NULL
GROUP BY runs.id
UNION ALL
SELECT runs.id,'time_series_refs',count(*),
       count(DISTINCT (ref.entity_id,ref.property_name,ref.source_asset_id,ref.identity_filter)),
       count(*)-count(DISTINCT (ref.entity_id,ref.property_name,ref.source_asset_id,ref.identity_filter))
FROM runs JOIN entity_timeseries_property_refs ref
 ON ref.materialization_run_id=runs.id
 AND ref.mapping_id=runs.mapping_id
 AND ref.project_id=runs.project_id
 AND ref.tenant_id IS NOT DISTINCT FROM runs.tenant_id
 AND ref.project_branch_id IS NOT DISTINCT FROM runs.project_branch_id
GROUP BY runs.id ORDER BY 1,2;
SQL

psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
  -o "$evidence_dir/profile_correctness.csv" <<SQL
WITH runs AS (
  SELECT id, mapping_id, project_id, tenant_id, project_branch_id
  FROM tabular_ontology_materialization_runs
  WHERE id=ANY(string_to_array('$run_array', ',')::uuid[])
), expected AS (
  SELECT runs.id run_id, contribution.entity_id
  FROM runs
  JOIN entity_tabular_contributions contribution
    ON contribution.materialization_run_id=runs.id
   AND contribution.mapping_id=runs.mapping_id
   AND contribution.project_id=runs.project_id
   AND contribution.tenant_id IS NOT DISTINCT FROM runs.tenant_id
   AND contribution.project_branch_id IS NOT DISTINCT FROM runs.project_branch_id
   AND contribution.relationship_id IS NULL
  GROUP BY runs.id, contribution.entity_id
), profile_scope AS (
  SELECT expected.run_id, expected.entity_id, profile.id profile_id,
         profile.freshness_status, profile.source_fingerprint
  FROM expected
  LEFT JOIN entity_profiles profile
    ON profile.entity_id=expected.entity_id
   AND profile.project_id=(SELECT project_id FROM runs WHERE id=expected.run_id)
   AND profile.tenant_id IS NOT DISTINCT FROM
       (SELECT tenant_id FROM runs WHERE id=expected.run_id)
   AND profile.project_branch_id IS NOT DISTINCT FROM
       (SELECT project_branch_id FROM runs WHERE id=expected.run_id)
)
SELECT runs.id run_id,
       count(DISTINCT expected.entity_id) expected_distinct_entities,
       count(DISTINCT profile_scope.profile_id) profile_rows,
       count(DISTINCT profile_scope.profile_id)
         FILTER (WHERE profile_scope.freshness_status='fresh') fresh_profiles,
       count(DISTINCT profile_scope.profile_id)
         FILTER (WHERE profile_scope.freshness_status='stale') stale_profiles,
       count(DISTINCT expected.entity_id)
         FILTER (WHERE profile_scope.profile_id IS NULL) missing_profiles,
       count(DISTINCT profile_scope.profile_id)
         FILTER (WHERE nullif(btrim(profile_scope.source_fingerprint),'') IS NOT NULL)
         nonempty_source_fingerprints,
       count(DISTINCT profile_scope.profile_id)
         FILTER (WHERE nullif(btrim(profile_scope.source_fingerprint),'') IS NULL)
         empty_source_fingerprints
FROM runs
LEFT JOIN expected ON expected.run_id=runs.id
LEFT JOIN profile_scope
  ON profile_scope.run_id=expected.run_id
 AND profile_scope.entity_id=expected.entity_id
GROUP BY runs.id
ORDER BY runs.id;
SQL

sample_seconds=${LODGE_EVIDENCE_PG_SAMPLE_SECONDS:-0}
sample_interval=${LODGE_EVIDENCE_PG_SAMPLE_INTERVAL:-2}
if (( sample_seconds > 0 )); then
  : >"$evidence_dir/pg_activity.jsonl"
  sample_started=$(date +%s)
  while (( $(date +%s) - sample_started < sample_seconds )); do
    psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 -v run_array="$run_array" -At <<'SQL' >>"$evidence_dir/pg_activity.jsonl"
SELECT json_build_object(
  'sampled_at',clock_timestamp(),'pid',pid,'application_name',application_name,
  'state',state,'wait_event_type',wait_event_type,'wait_event',wait_event,
  'query_start',query_start,'xact_start',xact_start,
  'blocking_pids',pg_blocking_pids(pid),'query_id',query_id
)
FROM pg_stat_activity
WHERE datname=current_database()
  AND EXISTS (
      SELECT 1
      FROM unnest(string_to_array(:'run_array', ',')::uuid[]) selected(run_id)
      WHERE application_name LIKE
            'materialization:' || selected.run_id::text || ':%'
  );
SQL
    sleep "$sample_interval"
  done
  psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
    -o "$evidence_dir/pg_locks.csv" -v run_array="$run_array" <<'SQL'
SELECT lock.pid,activity.application_name,lock.locktype,lock.mode,lock.granted,
       lock.relation::regclass relation,lock.transactionid,
       pg_blocking_pids(lock.pid) blocking_pids,activity.query_id
FROM pg_locks lock
JOIN pg_stat_activity activity USING (pid)
WHERE EXISTS (
    SELECT 1
    FROM unnest(string_to_array(:'run_array', ',')::uuid[]) selected(run_id)
    WHERE activity.application_name LIKE
          'materialization:' || selected.run_id::text || ':%'
)
ORDER BY lock.pid,lock.granted,lock.locktype,lock.mode;
SQL
fi

if [[ ${LODGE_EVIDENCE_AZURE_QUERY_STORE:-0} == 1 ]]; then
  : "${LODGE_EVIDENCE_START_ISO:?set LODGE_EVIDENCE_START_ISO}"
  : "${LODGE_EVIDENCE_END_ISO:?set LODGE_EVIDENCE_END_ISO}"
  if [[ ! -s $evidence_dir/pg_activity.jsonl ]]; then
    echo "Azure Query Store export requires attributable pg activity samples" >&2
    exit 2
  fi
  query_ids=$(jq -r 'select(.query_id != null) | .query_id' \
    "$evidence_dir/pg_activity.jsonl" | sort -nu | paste -sd, -)
  if [[ -n $query_ids && ! $query_ids =~ ^[0-9,-]+$ ]]; then
    echo "invalid sampled query IDs" >&2
    exit 2
  fi
  if [[ -n $query_ids ]]; then
    psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
      -v query_ids="$query_ids" \
      -v start_iso="$LODGE_EVIDENCE_START_ISO" \
      -v end_iso="$LODGE_EVIDENCE_END_ISO" \
      -o "$evidence_dir/azure_query_store.csv" <<'SQL'
SELECT query_id,execution_type,interval_start_time,interval_end_time,
       calls,total_time,min_time,max_time,mean_time,rows
FROM azure_sys.query_store.qs_view
WHERE query_id = ANY(string_to_array(:'query_ids', ',')::bigint[])
  AND interval_start_time >= :'start_iso'::timestamptz
  AND interval_end_time <= :'end_iso'::timestamptz
ORDER BY interval_start_time,query_id;
SQL
  else
    : >"$evidence_dir/azure_query_store.csv"
  fi
  psql "$LODGE_DATABASE_URL" -v ON_ERROR_STOP=1 --csv \
    -v snapshot_phase="$snapshot_phase" \
    -v start_iso="$LODGE_EVIDENCE_START_ISO" \
    -v end_iso="$LODGE_EVIDENCE_END_ISO" \
    -o "$evidence_dir/azure_wait_sampling_cluster_aggregate.csv" <<'SQL'
SELECT :'snapshot_phase' snapshot_phase,'cluster_aggregate' attribution_scope,waits.*
FROM azure_sys.query_store.pgms_wait_sampling_view waits
WHERE start_time >= :'start_iso'::timestamptz
  AND start_time <= :'end_iso'::timestamptz
ORDER BY start_time,event_type,event;
SQL
fi

if [[ -n ${LODGE_PROMETHEUS_URL:-} ]]; then
  start=${LODGE_EVIDENCE_START_EPOCH:-$(date -v-6H +%s 2>/dev/null || date -d '6 hours ago' +%s)}
  end=${LODGE_EVIDENCE_END_EPOCH:-$(date +%s)}
  for metric in seconds cpu_seconds thread_cpu_seconds calls items iteration_seconds \
    iteration_db_seconds iteration_items rss_megabytes db_calls db_seconds; do
    query="max without(instance,replica,job,status) (lodge_materialization_run_stage_${metric}{run=~\"${run_array//,/|}\"})"
    curl --fail --silent --show-error --get "$LODGE_PROMETHEUS_URL/api/v1/query_range" \
      --data-urlencode "query=$query" --data-urlencode "start=$start" \
      --data-urlencode "end=$end" --data-urlencode "step=15" \
      >"$evidence_dir/prometheus_${metric}.json"
  done
  for family in rows_processed rows_total work_units lifecycle_count timestamp_seconds; do
    query="max without(instance,replica,job,status) (lodge_materialization_run_${family}{run=~\"${run_array//,/|}\"})"
    curl --fail --silent --show-error --get "$LODGE_PROMETHEUS_URL/api/v1/query_range" \
      --data-urlencode "query=$query" --data-urlencode "start=$start" \
      --data-urlencode "end=$end" --data-urlencode "step=15" \
      >"$evidence_dir/prometheus_${family}.json"
  done
  curl --fail --silent --show-error --get "$LODGE_PROMETHEUS_URL/api/v1/query_range" \
    --data-urlencode "query=max without(instance,replica,job) (lodge_materialization_scratch)" \
    --data-urlencode "start=$start" --data-urlencode "end=$end" --data-urlencode "step=15" \
    >"$evidence_dir/prometheus_scratch.json"
fi

if [[ -n ${LODGE_AZURE_RESOURCE_ID:-} ]]; then
  az monitor metrics list-definitions --resource "$LODGE_AZURE_RESOURCE_ID" \
    --output json >"$evidence_dir/azure_metric_definitions.json"
  az monitor metrics list --resource "$LODGE_AZURE_RESOURCE_ID" \
    --start-time "${LODGE_EVIDENCE_START_ISO:?set LODGE_EVIDENCE_START_ISO}" \
    --end-time "${LODGE_EVIDENCE_END_ISO:?set LODGE_EVIDENCE_END_ISO}" \
    --interval PT1M --metrics "${LODGE_AZURE_METRICS:?set LODGE_AZURE_METRICS}" \
    --output json >"$evidence_dir/azure_metrics.json"
fi

if [[ -n ${LODGE_LOG_ANALYTICS_WORKSPACE_ID:-} && -n ${LODGE_LOG_ANALYTICS_QUERY:-} ]]; then
  az monitor log-analytics query --workspace "$LODGE_LOG_ANALYTICS_WORKSPACE_ID" \
    --analytics-query "$LODGE_LOG_ANALYTICS_QUERY" \
    --timespan "${LODGE_EVIDENCE_LOG_TIMESPAN:-PT6H}" --output json \
    >"$evidence_dir/container_logs.json"
fi

completion_tmp="$evidence_dir/.complete.json.tmp"
jq -n --arg completed_at "$(date -u +%FT%TZ)" --arg snapshot_phase "$snapshot_phase" \
  --arg prometheus_status "$prometheus_status" --arg azure_status "$azure_status" \
  --argjson prometheus_available "$prometheus_available" \
  --argjson azure_available "$azure_available" \
  '{completed_at:$completed_at,snapshot_phase:$snapshot_phase,
    prometheus_status:$prometheus_status,azure_status:$azure_status,
    prometheus_available:$prometheus_available,azure_available:$azure_available,
    complete:true}' \
  >"$completion_tmp"
mv "$completion_tmp" "$evidence_dir/complete.json"

echo "$evidence_dir"
