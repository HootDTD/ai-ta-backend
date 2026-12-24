/*
 * Apollo stages: three new tables for the stages leading up to Teach Apollo.
 *
 * Additive only. No column is added to an existing table, so backend code may
 * merge before this file is applied anywhere; the APOLLO_STAGES_TABLES_READY
 * latch is set by a human after applying it.
 *
 * * app.stage_attempts -- one row per attempt started at stage 1, 2, 3 or 5
 *   (stage 4 never gets one). Forced RLS. Granted to app_runtime only, NOT to
 *   authenticated: a row here decides whether a problem counts as practised.
 *   UPDATE is column-level so a row cannot be re-pointed at another attempt.
 * * internal.problem_step_scripts -- service-written; app_runtime may read.
 * * internal.problem_authoring_jobs -- owner sessions only.
 *
 * RE-RUNNABLE: IF NOT EXISTS for tables and indexes, DROP POLICY IF EXISTS
 * before CREATE POLICY. Checks name objects, never totals. Applying to remote
 * projects (TEST, prod) is a human step -- agents never apply remote migrations.
 */

SET lock_timeout = '5s';
SET statement_timeout = '5min';

BEGIN;

DO $preconditions$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_runtime') THEN
        RAISE EXCEPTION 'apollo_stages precondition failed: role app_runtime is missing';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        RAISE EXCEPTION 'apollo_stages precondition failed: role authenticated is missing';
    END IF;
    IF to_regclass('auth.users') IS NULL
       OR to_regclass('app.courses') IS NULL
       OR to_regclass('app.course_memberships') IS NULL
       OR to_regclass('app.concepts') IS NULL
       OR to_regclass('app.problems') IS NULL
       OR to_regclass('app.problem_attempts') IS NULL THEN
        RAISE EXCEPTION 'apollo_stages precondition failed: app schema v1 is missing';
    END IF;
    -- The policies below read both tables as the caller.
    IF NOT has_table_privilege('app_runtime', 'app.course_memberships', 'SELECT')
       OR NOT has_table_privilege('app_runtime', 'app.problem_attempts', 'SELECT') THEN
        RAISE EXCEPTION 'apollo_stages precondition failed: app_runtime lacks SELECT on a policy table';
    END IF;
END
$preconditions$;

CREATE TABLE IF NOT EXISTS app.stage_attempts (
    attempt_id bigint PRIMARY KEY REFERENCES app.problem_attempts(id) ON DELETE CASCADE,
    course_id bigint NOT NULL REFERENCES app.courses(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
    problem_id bigint NOT NULL REFERENCES app.problems(id) ON DELETE RESTRICT,
    stage smallint NOT NULL,
    started_stage smallint NOT NULL,
    opened_at timestamptz,
    practice_state jsonb NOT NULL DEFAULT '{}'::jsonb,
    practice_rev integer NOT NULL DEFAULT 0,
    turn_claimed_at timestamptz,
    practice_completed_at timestamptz,
    xp_awarded integer,
    report jsonb,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT stage_attempts__stage__check CHECK (stage IN (1, 2, 3, 5)),
    CONSTRAINT stage_attempts__started_stage__check CHECK (started_stage IN (1, 2, 3, 5)),
    -- "=" also states exam-stays-exam; "stage <= started_stage" implies that half today.
    CONSTRAINT stage_attempts__stage_order__check
        CHECK (stage <= started_stage AND ((started_stage = 5) = (stage = 5))),
    CONSTRAINT stage_attempts__practice_rev__check CHECK (practice_rev >= 0),
    CONSTRAINT stage_attempts__xp_awarded__check CHECK (xp_awarded IS NULL OR xp_awarded >= 0),
    CONSTRAINT stage_attempts__completion__check
        CHECK ((practice_completed_at IS NULL) = (xp_awarded IS NULL)
               AND (practice_completed_at IS NULL OR stage IN (1, 2, 3))),
    CONSTRAINT stage_attempts__opened_at__check CHECK (opened_at IS NULL OR stage IN (1, 2, 3)),
    CONSTRAINT stage_attempts__turn_claimed_at__check
        CHECK (turn_claimed_at IS NULL OR stage IN (1, 2, 3)),
    CONSTRAINT stage_attempts__report__check
        CHECK (report IS NULL OR (stage = 5 AND jsonb_typeof(report) = 'object')),
    CONSTRAINT stage_attempts__practice_state__object_check
        CHECK (jsonb_typeof(practice_state) = 'object')
);

CREATE INDEX IF NOT EXISTS stage_attempts__user_course__idx
    ON app.stage_attempts (user_id, course_id);
CREATE INDEX IF NOT EXISTS stage_attempts__problem_user_stage__idx
    ON app.stage_attempts (problem_id, user_id, stage);
CREATE INDEX IF NOT EXISTS stage_attempts__course_id__idx
    ON app.stage_attempts (course_id);

ALTER TABLE app.stage_attempts ENABLE ROW LEVEL SECURITY;
ALTER TABLE app.stage_attempts FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS stage_attempts__owner_or_teacher_select ON app.stage_attempts;
CREATE POLICY stage_attempts__owner_or_teacher_select ON app.stage_attempts
    FOR SELECT TO authenticated USING (
        -- 'teacher' is also covered by the OR below: listed so own-row access stands without it.
        (user_id = (SELECT auth.uid()) AND course_id IN (
            SELECT cm.course_id FROM app.course_memberships AS cm
            WHERE cm.user_id = (SELECT auth.uid())
              AND cm.role = ANY (ARRAY['student', 'teacher'])
        ))
        OR course_id IN (
            SELECT cm.course_id FROM app.course_memberships AS cm
            WHERE cm.user_id = (SELECT auth.uid()) AND cm.role = 'teacher'
        )
    );

-- The primary key is another table's id, so an insert is also bound to the
-- caller's own attempt: otherwise a classmate could claim it first.
DROP POLICY IF EXISTS stage_attempts__owner_insert ON app.stage_attempts;
CREATE POLICY stage_attempts__owner_insert ON app.stage_attempts FOR INSERT TO authenticated
    WITH CHECK (
        user_id = (SELECT auth.uid())
        AND course_id IN (
            SELECT cm.course_id FROM app.course_memberships AS cm
            WHERE cm.user_id = (SELECT auth.uid())
              AND cm.role = ANY (ARRAY['student', 'teacher'])
        )
        AND EXISTS (
            SELECT 1 FROM app.problem_attempts AS parent
            WHERE parent.id = stage_attempts.attempt_id
              AND parent.user_id = (SELECT auth.uid())
              AND parent.course_id = stage_attempts.course_id
              AND parent.problem_id = stage_attempts.problem_id
        )
    );

DROP POLICY IF EXISTS stage_attempts__owner_update ON app.stage_attempts;
CREATE POLICY stage_attempts__owner_update ON app.stage_attempts FOR UPDATE TO authenticated
    USING (user_id = (SELECT auth.uid()) AND course_id IN (
        SELECT cm.course_id FROM app.course_memberships AS cm
        WHERE cm.user_id = (SELECT auth.uid())
          AND cm.role = ANY (ARRAY['student', 'teacher'])
    ))
    -- Equals USING on purpose: loosening USING later must not loosen what a row may become.
    WITH CHECK (user_id = (SELECT auth.uid()) AND course_id IN (
        SELECT cm.course_id FROM app.course_memberships AS cm
        WHERE cm.user_id = (SELECT auth.uid())
          AND cm.role = ANY (ARRAY['student', 'teacher'])
    ));

REVOKE ALL ON app.stage_attempts FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT ON app.stage_attempts TO app_runtime;
GRANT UPDATE (stage, opened_at, practice_state, practice_rev, turn_claimed_at,
              practice_completed_at, xp_awarded, report, updated_at)
    ON app.stage_attempts TO app_runtime;

CREATE TABLE IF NOT EXISTS internal.problem_step_scripts (
    problem_id bigint PRIMARY KEY REFERENCES app.problems(id) ON DELETE CASCADE,
    course_id bigint NOT NULL REFERENCES app.courses(id) ON DELETE CASCADE,
    status text NOT NULL,
    unusable_reason text,
    script jsonb NOT NULL DEFAULT '{}'::jsonb,
    script_sha text NOT NULL,
    solution_fingerprint text NOT NULL,
    model text,
    reasoning_effort text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT problem_step_scripts__status__check CHECK (status IN ('usable', 'unusable')),
    CONSTRAINT problem_step_scripts__script__object_check CHECK (jsonb_typeof(script) = 'object')
);

CREATE INDEX IF NOT EXISTS problem_step_scripts__course_status__idx
    ON internal.problem_step_scripts (course_id, status);

-- Deleting a concept or problem removes its ledger rows: any other action
-- breaks the teacher's delete routes once job rows exist.
CREATE TABLE IF NOT EXISTS internal.problem_authoring_jobs (
    id bigint GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
    course_id bigint NOT NULL REFERENCES app.courses(id) ON DELETE CASCADE,
    concept_id bigint NOT NULL REFERENCES app.concepts(id) ON DELETE CASCADE,
    difficulty text NOT NULL,
    kind text NOT NULL,
    problem_id bigint REFERENCES app.problems(id) ON DELETE CASCADE,
    slot smallint NOT NULL DEFAULT 0,
    state text NOT NULL DEFAULT 'queued',
    lease_owner text,
    lease_expires_at timestamptz,
    attempt_count integer NOT NULL DEFAULT 0,
    next_attempt_at timestamptz,
    last_error text,
    discard_check text,
    discard_reason text,
    result_problem_id bigint REFERENCES app.problems(id) ON DELETE SET NULL,
    model text,
    llm_calls integer NOT NULL DEFAULT 0,
    llm_tokens_in bigint NOT NULL DEFAULT 0,
    llm_tokens_out bigint NOT NULL DEFAULT 0,
    llm_cost_usd numeric(12,6) NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    CONSTRAINT problem_authoring_jobs__difficulty__check
        CHECK (difficulty IN ('intro', 'standard', 'hard')),
    CONSTRAINT problem_authoring_jobs__kind__check CHECK (kind IN ('problem', 'step_script')),
    CONSTRAINT problem_authoring_jobs__state__check
        CHECK (state IN ('queued', 'processing', 'completed', 'discarded', 'failed')),
    CONSTRAINT problem_authoring_jobs__step_script_problem__check
        CHECK (kind <> 'step_script' OR problem_id IS NOT NULL),
    CONSTRAINT problem_authoring_jobs__counts__check CHECK (
        slot >= 0 AND attempt_count >= 0 AND llm_calls >= 0
        AND llm_tokens_in >= 0 AND llm_tokens_out >= 0 AND llm_cost_usd >= 0
    )
);

-- Enqueue with a target-less ON CONFLICT DO NOTHING: a conflict target carrying
-- bind parameters stops matching this index once the plan turns generic.
CREATE UNIQUE INDEX IF NOT EXISTS problem_authoring_jobs__open_slot__uidx
    ON internal.problem_authoring_jobs
       (course_id, concept_id, difficulty, kind, (COALESCE(problem_id, 0)), slot)
    WHERE state IN ('queued', 'processing');
CREATE INDEX IF NOT EXISTS problem_authoring_jobs__dequeue__idx
    ON internal.problem_authoring_jobs (state, next_attempt_at, created_at);
CREATE INDEX IF NOT EXISTS problem_authoring_jobs__concept_finished__idx
    ON internal.problem_authoring_jobs (concept_id, finished_at);
CREATE INDEX IF NOT EXISTS problem_authoring_jobs__course_created__idx
    ON internal.problem_authoring_jobs (course_id, created_at);
CREATE INDEX IF NOT EXISTS problem_authoring_jobs__problem_id__idx
    ON internal.problem_authoring_jobs (problem_id) WHERE problem_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS problem_authoring_jobs__result_problem_id__idx
    ON internal.problem_authoring_jobs (result_problem_id) WHERE result_problem_id IS NOT NULL;

REVOKE ALL ON internal.problem_step_scripts, internal.problem_authoring_jobs
    FROM PUBLIC, anon, authenticated;
GRANT SELECT ON internal.problem_step_scripts TO app_runtime;

DO $postconditions$
BEGIN
    IF NOT (SELECT relrowsecurity AND relforcerowsecurity
            FROM pg_class WHERE oid = 'app.stage_attempts'::regclass) THEN
        RAISE EXCEPTION 'apollo_stages postcondition failed: app.stage_attempts lacks forced RLS';
    END IF;
    IF EXISTS (
        SELECT 1
        FROM (VALUES ('stage_attempts__owner_or_teacher_select'),
                     ('stage_attempts__owner_insert'),
                     ('stage_attempts__owner_update')) AS expected(name)
        WHERE NOT EXISTS (
            SELECT 1 FROM pg_policy AS p
            WHERE p.polrelid = 'app.stage_attempts'::regclass
              AND p.polname = expected.name
              AND coalesce(pg_get_expr(p.polqual, p.polrelid), '')
                  || coalesce(pg_get_expr(p.polwithcheck, p.polrelid), '')
                  NOT LIKE '%has_course_role%'
        )
    ) THEN
        RAISE EXCEPTION 'apollo_stages postcondition failed: a stage_attempts policy is missing or calls has_course_role';
    END IF;
    IF has_any_column_privilege('authenticated', 'app.stage_attempts', 'SELECT, INSERT, UPDATE')
       OR has_table_privilege('app_runtime', 'app.stage_attempts', 'UPDATE, DELETE') THEN
        RAISE EXCEPTION 'apollo_stages postcondition failed: app.stage_attempts is over-granted';
    END IF;
    IF NOT has_table_privilege('app_runtime', 'internal.problem_step_scripts', 'SELECT')
       OR has_table_privilege('app_runtime', 'internal.problem_step_scripts', 'INSERT, UPDATE, DELETE')
       OR has_table_privilege('app_runtime', 'internal.problem_authoring_jobs', 'SELECT, INSERT, UPDATE, DELETE')
       OR has_table_privilege('authenticated', 'internal.problem_step_scripts', 'SELECT, INSERT, UPDATE, DELETE')
       OR has_table_privilege('authenticated', 'internal.problem_authoring_jobs', 'SELECT, INSERT, UPDATE, DELETE') THEN
        RAISE EXCEPTION 'apollo_stages postcondition failed: internal stage tables are mis-granted';
    END IF;
END
$postconditions$;

COMMIT;
