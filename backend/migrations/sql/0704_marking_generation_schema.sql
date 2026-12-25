-- Durable checkpoints for one marking generation. Rows hold only identifiers:
-- the live decisions stay in steward_markings and are rederived from current
-- edges, so a stopped worker resumes from these tables and repeats no step.
CREATE TABLE lodge_private.marking_generation_progress (
    generation_id uuid PRIMARY KEY REFERENCES lodge_private.access_source_generations(id),
    phase text NOT NULL DEFAULT 'withdraw' CHECK(phase IN ('withdraw','expand','publish')),
    seeded boolean NOT NULL DEFAULT false,
    withdraw_cursor uuid,
    withdraw_removed bigint NOT NULL DEFAULT 0 CHECK(withdraw_removed>=0),
    handled bigint NOT NULL DEFAULT 0 CHECK(handled>=0)
);
CREATE TABLE lodge_private.marking_generation_frontier (
    generation_id uuid NOT NULL REFERENCES lodge_private.access_source_generations(id),
    source_id uuid NOT NULL,
    seq bigint GENERATED ALWAYS AS IDENTITY,
    started boolean NOT NULL DEFAULT false,
    edge_cursor uuid,
    copy_cursor uuid,
    copies_expanded boolean NOT NULL DEFAULT false,
    expanded boolean NOT NULL DEFAULT false,
    PRIMARY KEY(generation_id,source_id)
);
CREATE INDEX ix_marking_generation_frontier_next ON lodge_private.marking_generation_frontier
    (generation_id,seq) WHERE NOT expanded;
CREATE TABLE lodge_private.marking_generation_visited (
    generation_id uuid NOT NULL REFERENCES lodge_private.access_source_generations(id),
    root_source_id uuid NOT NULL,
    project_id uuid NOT NULL,
    target_kind text NOT NULL,
    target_id uuid NOT NULL,
    property_name text NOT NULL,
    key_id uuid NOT NULL,
    PRIMARY KEY(generation_id,root_source_id,project_id,target_kind,target_id,property_name,key_id)
);
DO $private_tables$
DECLARE relation text;
BEGIN
    FOREACH relation IN ARRAY ARRAY['marking_generation_progress','marking_generation_frontier',
        'marking_generation_visited'] LOOP
        EXECUTE format('ALTER TABLE lodge_private.%I ENABLE ROW LEVEL SECURITY',relation);
        EXECUTE format('REVOKE ALL ON lodge_private.%I FROM PUBLIC',relation);
    END LOOP;
END
$private_tables$;
