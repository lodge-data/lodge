-- A partially completed DDL retry may have removed some tables. Every table
-- still present must match the retained source before any further removal.
-- Reconstruct typed rows to compare timestamptz instants independently of the
-- capture session timezone. Compare the complete key set separately so typed
-- reconstruction cannot silently accept an omitted or unknown source field.
DO $retirement$
DECLARE item record; changed boolean;
BEGIN
    IF to_regclass('public.access_marking_assignments') IS NOT NULL
       AND to_regclass('public.access_markings') IS NOT NULL
       AND to_regclass('public.access_marking_authorities') IS NOT NULL
       AND to_regclass('public.access_marking_eligibilities') IS NOT NULL THEN
        PERFORM lodge_private.assert_legacy_marking_sources_ready();
    END IF;
    FOR item IN SELECT * FROM (VALUES
        ('subject_scope_policies','0705'),
        ('subject_identity_rules','0705'),
        ('subject_assignments','0705'),
        ('principal_subject_bindings','0705'),
        ('subject_reconciliation_runs','0705')
    ) source(relation,revision) LOOP
        IF to_regclass('public.'||item.relation) IS NULL THEN CONTINUE; END IF;
        EXECUTE format('SELECT EXISTS(
            SELECT 1 FROM (SELECT id,to_jsonb(original) body FROM public.%I original) original
            FULL JOIN (SELECT source_id id,source_snapshot raw,
                to_jsonb(jsonb_populate_record(NULL::public.%I,source_snapshot)) body
                FROM lodge_private.legacy_access_sources
                WHERE source_table=$1 AND revision=$2) saved USING(id)
            WHERE original.body IS DISTINCT FROM saved.body
               OR ARRAY(SELECT jsonb_object_keys(original.body) ORDER BY 1)
                    IS DISTINCT FROM ARRAY(SELECT jsonb_object_keys(saved.raw) ORDER BY 1))',
                item.relation,item.relation)
            INTO changed USING item.relation,item.revision;
        IF changed THEN
            RAISE EXCEPTION 'Legacy access source changed after conversion: %',item.relation
                USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR item IN SELECT * FROM (VALUES
        ('access_markings','vocabulary'),
        ('access_marking_authorities','authority'),
        ('access_marking_eligibilities','clearance'),
        ('access_marking_assignments','assignment')
    ) source(relation,kind) LOOP
        IF to_regclass('public.'||item.relation) IS NULL THEN CONTINUE; END IF;
        EXECUTE format('SELECT EXISTS(
            SELECT 1 FROM (SELECT id,to_jsonb(original) body FROM public.%I original) original
            FULL JOIN (SELECT source_id id,source_snapshot raw,
                to_jsonb(jsonb_populate_record(NULL::public.%I,source_snapshot)) body
                FROM lodge_private.marking_retirement_evidence
                WHERE source_kind=$1 AND ($1=''assignment'' OR project_id IS NULL)) saved USING(id)
            WHERE original.body IS DISTINCT FROM saved.body
               OR ARRAY(SELECT jsonb_object_keys(original.body) ORDER BY 1)
                    IS DISTINCT FROM ARRAY(SELECT jsonb_object_keys(saved.raw) ORDER BY 1))',
                item.relation,item.relation)
            INTO changed USING item.kind;
        IF changed THEN
            RAISE EXCEPTION 'Legacy marking source changed after conversion: %',item.relation
                USING ERRCODE='23514';
        END IF;
    END LOOP;
    FOR item IN SELECT * FROM (VALUES
        ('asset_audience_policies','audience_policy'),
        ('asset_audience_grants','audience_grant')
    ) source(relation,kind) LOOP
        IF to_regclass('public.'||item.relation) IS NULL THEN CONTINUE; END IF;
        EXECUTE format('SELECT EXISTS(
            SELECT 1 FROM (SELECT id,to_jsonb(original) body FROM public.%I original) original
            FULL JOIN (SELECT source_id id,source_snapshot raw,
                to_jsonb(jsonb_populate_record(NULL::public.%I,source_snapshot)) body
                FROM lodge_private.access_retirement_sources
                WHERE source_kind=$1) saved USING(id)
            WHERE original.body IS DISTINCT FROM saved.body
               OR ARRAY(SELECT jsonb_object_keys(original.body) ORDER BY 1)
                    IS DISTINCT FROM ARRAY(SELECT jsonb_object_keys(saved.raw) ORDER BY 1))',
                item.relation,item.relation)
            INTO changed USING item.kind;
        IF changed THEN
            RAISE EXCEPTION 'Legacy audience source changed after conversion: %',item.relation
                USING ERRCODE='23514';
        END IF;
    END LOOP;
END
$retirement$;
