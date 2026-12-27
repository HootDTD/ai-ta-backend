/*
 * What a chat question made with the whiteboard or the microphone consisted of:
 * its timed transcript segments, ink timeline, sketch image, and how Hoot read it.
 *
 * Additive only: one new table beside app.chat_messages. The backend reads a
 * missing table as "no work", so it may merge before this file is applied.
 *
 * Forced RLS, granted to app_runtime only. No UPDATE or DELETE policy or grant:
 * rows are immutable and leave with their message, chat or course by cascade.
 *
 * RE-RUNNABLE: IF NOT EXISTS for the table and indexes, DROP POLICY IF EXISTS
 * before CREATE POLICY. Applying to remote projects (TEST, prod) is a human
 * step -- agents never apply remote migrations.
 */

SET lock_timeout = '5s';
SET statement_timeout = '5min';

BEGIN;

DO $preconditions$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_runtime') THEN
        RAISE EXCEPTION 'chat_message_work precondition failed: role app_runtime is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        RAISE EXCEPTION 'chat_message_work precondition failed: role authenticated is missing';
    END IF;
    IF to_regclass('app.courses') IS NULL
       OR to_regclass('app.course_memberships') IS NULL
       OR to_regclass('app.learning_activities') IS NULL
       OR to_regclass('app.chat_messages') IS NULL THEN
        RAISE EXCEPTION 'chat_message_work precondition failed: app schema v1 is missing';
    END IF;
    -- The policies below read these tables as the caller.
    IF NOT has_table_privilege('app_runtime', 'app.course_memberships', 'SELECT')
       OR NOT has_table_privilege('app_runtime', 'app.learning_activities', 'SELECT')
       OR NOT has_table_privilege('app_runtime', 'app.chat_messages', 'SELECT') THEN
        RAISE EXCEPTION 'chat_message_work precondition failed: app_runtime lacks SELECT on a policy table';
    END IF;
END
$preconditions$;

CREATE TABLE IF NOT EXISTS app.chat_message_work (
    message_id bigint PRIMARY KEY REFERENCES app.chat_messages(id) ON DELETE CASCADE,
    course_id bigint NOT NULL REFERENCES app.courses(id) ON DELETE CASCADE,
    learning_activity_id bigint NOT NULL REFERENCES app.learning_activities(id) ON DELETE CASCADE,
    speech jsonb NOT NULL DEFAULT '[]'::jsonb,
    ink jsonb NOT NULL DEFAULT '[]'::jsonb,
    sketch_png bytea,
    sketch_width integer,
    sketch_height integer,
    reading jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT chat_message_work__speech__array_check CHECK (jsonb_typeof(speech) = 'array'),
    CONSTRAINT chat_message_work__ink__array_check CHECK (jsonb_typeof(ink) = 'array'),
    CONSTRAINT chat_message_work__reading__object_check CHECK (jsonb_typeof(reading) = 'object'),
    CONSTRAINT chat_message_work__sketch__check
        CHECK (num_nulls(sketch_png, sketch_width, sketch_height) IN (0, 3)),
    -- Equals SKETCH_BYTES in inputs/work/limits.py.
    CONSTRAINT chat_message_work__sketch_png__size_check
        CHECK (octet_length(sketch_png) <= 1500000),
    CONSTRAINT chat_message_work__ink_needs_sketch__check
        CHECK (sketch_png IS NOT NULL OR ink = '[]'::jsonb)
);

CREATE INDEX IF NOT EXISTS chat_message_work__course_id__idx
    ON app.chat_message_work (course_id);
CREATE INDEX IF NOT EXISTS chat_message_work__learning_activity_id__idx
    ON app.chat_message_work (learning_activity_id);

ALTER TABLE app.chat_message_work ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.chat_message_work FORCE ROW LEVEL SECURITY;

-- The primary key is another table's id, so both policies are bound to the
-- caller's own message: otherwise a classmate could claim it first.
DROP POLICY IF EXISTS chat_message_work__owner_select ON app.chat_message_work;
CREATE POLICY chat_message_work__owner_select ON app.chat_message_work
    FOR SELECT TO authenticated USING (
        chat_message_work.course_id IN (
            SELECT cm.course_id FROM app.course_memberships AS cm
            WHERE cm.user_id = (SELECT auth.uid())
              AND cm.role = ANY (ARRAY['student', 'teacher'])
        )
        AND EXISTS (
            SELECT 1 FROM app.chat_messages AS m
            JOIN app.learning_activities AS a ON a.id = m.learning_activity_id
            WHERE m.id = chat_message_work.message_id
              AND m.learning_activity_id = chat_message_work.learning_activity_id
              AND m.course_id = chat_message_work.course_id
              AND m.role = 'user'
              AND a.modality = 'chat'
              AND a.user_id = (SELECT auth.uid())
        )
    );

DROP POLICY IF EXISTS chat_message_work__owner_insert ON app.chat_message_work;
CREATE POLICY chat_message_work__owner_insert ON app.chat_message_work
    FOR INSERT TO authenticated WITH CHECK (
        chat_message_work.course_id IN (
            SELECT cm.course_id FROM app.course_memberships AS cm
            WHERE cm.user_id = (SELECT auth.uid())
              AND cm.role = ANY (ARRAY['student', 'teacher'])
        )
        AND EXISTS (
            SELECT 1 FROM app.chat_messages AS m
            JOIN app.learning_activities AS a ON a.id = m.learning_activity_id
            WHERE m.id = chat_message_work.message_id
              AND m.learning_activity_id = chat_message_work.learning_activity_id
              AND m.course_id = chat_message_work.course_id
              AND m.role = 'user'
              AND a.modality = 'chat'
              AND a.user_id = (SELECT auth.uid())
        )
    );

REVOKE ALL ON app.chat_message_work FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON app.chat_message_work TO app_runtime;

DO $postconditions$
BEGIN
    IF NOT (SELECT relrowsecurity AND relforcerowsecurity
            FROM pg_class WHERE oid = 'app.chat_message_work'::regclass) THEN
        RAISE EXCEPTION 'chat_message_work postcondition failed: the table lacks forced RLS';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM (VALUES ('chat_message_work__owner_select'),
                     ('chat_message_work__owner_insert')) AS expected(name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_policy AS p
            WHERE p.polrelid = 'app.chat_message_work'::regclass
              AND p.polname = expected.name
              AND coalesce(pg_get_expr(p.polqual, p.polrelid), '')
                  || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '')
                  NOT LIKE '%has_course_role%'
        )
    ) THEN
        RAISE EXCEPTION 'chat_message_work postcondition failed: a policy is missing or calls has_course_role';
    END IF;
    IF has_any_column_privilege('authenticated', 'app.chat_message_work', 'SELECT, INSERT, UPDATE')
       OR has_any_column_privilege('app_runtime', 'app.chat_message_work', 'UPDATE')
       OR has_table_privilege('app_runtime', 'app.chat_message_work', 'DELETE') THEN
        RAISE EXCEPTION 'chat_message_work postcondition failed: the table is over-granted';
    END IF;
END
$postconditions$;

COMMIT;
