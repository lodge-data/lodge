-- Writers share a project's table-storage lock; only cleanup takes it alone.
--
-- Every insert, update or delete on a relation that references table storage
-- runs a trigger that took this lock exclusively and kept it until commit. Any
-- long transaction in a project (a connector sync batch, a materialization
-- phase) therefore blocked every other writer in that project, and two
-- writers that took two projects' locks in different statements deadlocked.
--
-- Writers do not need to exclude each other: each locks the object rows it
-- changes (SELECT ... FOR UPDATE on table_storage_objects), which orders two
-- writers of the same object. The lock exists so cleanup never deletes an
-- object while a writer may still be referencing it. Cleanup takes the lock
-- exclusively, so it waits for every writer in flight and blocks new ones.

CREATE OR REPLACE FUNCTION lodge_private.table_storage_lock(p_project uuid) RETURNS void
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT pg_advisory_xact_lock_shared(hashtextextended('table-storage:'||p_project::text,1963))
$fn$;

CREATE FUNCTION lodge_private.table_storage_cleanup_lock(p_project uuid) RETURNS void
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public,pg_temp AS $fn$
    SELECT pg_advisory_xact_lock(hashtextextended('table-storage:'||p_project::text,1963))
$fn$;

REVOKE ALL ON FUNCTION lodge_private.table_storage_cleanup_lock(uuid) FROM PUBLIC;
