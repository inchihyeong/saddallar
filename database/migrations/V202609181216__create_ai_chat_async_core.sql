-- AI chat asynchronous workflow core schema
-- Flyway: V202609181216__create_ai_chat_async_core.sql
-- PostgreSQL 16
-- Existing migrations and Java time mappings use TIMESTAMP without time zone;
-- keep the async workflow timestamps on that project-wide convention.
--
-- Design invariants:
-- 1) At most one active AI job (REQUESTED/PROCESSING) per chat.
-- 2) PostgreSQL owns business state. Kafka/SSE are transport/notification layers.
-- 3) ai_job_events is append-only and event_id provides exact-event dedup within retention.
-- 4) Outbox publication is at-least-once; consumers must remain idempotent.

CREATE TABLE ai_jobs (
    ai_job_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    chat_id BIGINT NOT NULL,
    user_message_id BIGINT NOT NULL,
    assistant_message_id BIGINT,

    request_event_id UUID NOT NULL,

    status VARCHAR(20) NOT NULL,

    deadline_at TIMESTAMP NOT NULL,
    started_at TIMESTAMP,
    last_activity_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,

    terminal_code VARCHAR(64),

    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_ai_jobs_chat
        FOREIGN KEY (chat_id)
        REFERENCES chats(chat_id)
        ON DELETE CASCADE,

    CONSTRAINT fk_ai_jobs_user_message
        FOREIGN KEY (user_message_id)
        REFERENCES messages(message_id),

    CONSTRAINT fk_ai_jobs_assistant_message
        FOREIGN KEY (assistant_message_id)
        REFERENCES messages(message_id),

    CONSTRAINT uk_ai_jobs_user_message
        UNIQUE (user_message_id),

    CONSTRAINT uk_ai_jobs_assistant_message
        UNIQUE (assistant_message_id),

    CONSTRAINT uk_ai_jobs_request_event
        UNIQUE (request_event_id),

    CONSTRAINT ck_ai_jobs_status
        CHECK (
            status IN (
                'REQUESTED',
                'PROCESSING',
                'COMPLETED',
                'FAILED',
                'CANCELLED'
            )
        ),

    CONSTRAINT ck_ai_jobs_deadline
        CHECK (deadline_at > created_at),

    CONSTRAINT ck_ai_jobs_started_at
        CHECK (
            started_at IS NULL
            OR started_at >= created_at
        ),

    CONSTRAINT ck_ai_jobs_finished_at
        CHECK (
            finished_at IS NULL
            OR finished_at >= created_at
        ),

    CONSTRAINT ck_ai_jobs_processing_started
        CHECK (
            status <> 'PROCESSING'
            OR started_at IS NOT NULL
        ),

    CONSTRAINT ck_ai_jobs_state_shape
        CHECK (
            (
                status IN ('REQUESTED', 'PROCESSING')
                AND assistant_message_id IS NULL
                AND finished_at IS NULL
                AND terminal_code IS NULL
            )
            OR
            (
                status = 'COMPLETED'
                AND assistant_message_id IS NOT NULL
                AND finished_at IS NOT NULL
                AND terminal_code IS NULL
            )
            OR
            (
                status IN ('FAILED', 'CANCELLED')
                AND assistant_message_id IS NULL
                AND finished_at IS NOT NULL
                AND terminal_code IS NOT NULL
            )
        )
);

-- Core business invariant: one active AI job per chat.
CREATE UNIQUE INDEX uk_ai_jobs_chat_active
    ON ai_jobs(chat_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');

CREATE INDEX idx_ai_jobs_chat_latest
    ON ai_jobs(chat_id, ai_job_id DESC);

CREATE INDEX idx_ai_jobs_active_deadline
    ON ai_jobs(deadline_at, ai_job_id)
    WHERE status IN ('REQUESTED', 'PROCESSING');


CREATE TABLE ai_job_events (
    ai_job_event_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    event_id UUID NOT NULL,
    ai_job_id BIGINT NOT NULL,

    -- Nullable because backend-generated events such as AI_JOB_TIMED_OUT /
    -- AI_JOB_CANCELLED may not belong to a Python execution.
    execution_id UUID,

    event_type VARCHAR(64) NOT NULL,
    event_version SMALLINT NOT NULL,
    producer VARCHAR(32) NOT NULL,

    -- Nullable for backend-generated lifecycle events.
    -- Python-produced execution events must provide this at the application-contract layer.
    sequence_no INTEGER,

    tool_call_id UUID,
    tool_code VARCHAR(100),
    public_message VARCHAR(500),

    payload JSONB NOT NULL DEFAULT '{}'::jsonb,

    occurred_at TIMESTAMP NOT NULL,
    recorded_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    CONSTRAINT fk_ai_job_events_job
        FOREIGN KEY (ai_job_id)
        REFERENCES ai_jobs(ai_job_id)
        ON DELETE CASCADE,

    CONSTRAINT uk_ai_job_events_event
        UNIQUE (event_id),

    CONSTRAINT ck_ai_job_events_version
        CHECK (event_version > 0),

    CONSTRAINT ck_ai_job_events_sequence
        CHECK (
            sequence_no IS NULL
            OR sequence_no > 0
        )
);

-- Not UNIQUE: sequence_no is observability/ordering metadata, not a correctness identity.
CREATE INDEX idx_ai_job_events_job_order
    ON ai_job_events(
        ai_job_id,
        execution_id,
        sequence_no,
        recorded_at,
        ai_job_event_id
    );

CREATE INDEX idx_ai_job_events_recorded_at
    ON ai_job_events(recorded_at, ai_job_event_id);


CREATE TABLE outbox_events (
    outbox_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    event_id UUID NOT NULL,

    aggregate_type VARCHAR(50) NOT NULL,
    aggregate_id BIGINT NOT NULL,

    topic VARCHAR(100) NOT NULL,
    message_key VARCHAR(100) NOT NULL,

    event_type VARCHAR(64) NOT NULL,
    event_version SMALLINT NOT NULL,

    -- Contains the fully materialized immutable Kafka envelope, including
    -- the AI request context snapshot. Relay must not reconstruct it later.
    event_body JSONB NOT NULL,

    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',

    attempt_count INTEGER NOT NULL DEFAULT 0,

    available_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,

    locked_by VARCHAR(128),
    locked_until TIMESTAMP,

    last_error_code VARCHAR(64),

    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    published_at TIMESTAMP,
    failed_at TIMESTAMP,

    CONSTRAINT uk_outbox_events_event
        UNIQUE (event_id),

    CONSTRAINT ck_outbox_events_status
        CHECK (
            status IN (
                'PENDING',
                'PUBLISHING',
                'PUBLISHED',
                'FAILED'
            )
        ),

    CONSTRAINT ck_outbox_events_attempt_count
        CHECK (attempt_count >= 0),

    CONSTRAINT ck_outbox_events_event_version
        CHECK (event_version > 0),

    CONSTRAINT ck_outbox_events_message_key
        CHECK (length(message_key) > 0),

    CONSTRAINT ck_outbox_events_state_shape
        CHECK (
            (
                status = 'PENDING'
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHING'
                AND locked_by IS NOT NULL
                AND locked_until IS NOT NULL
                AND published_at IS NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'PUBLISHED'
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NOT NULL
                AND failed_at IS NULL
            )
            OR
            (
                status = 'FAILED'
                AND locked_by IS NULL
                AND locked_until IS NULL
                AND published_at IS NULL
                AND failed_at IS NOT NULL
            )
        )
);

CREATE INDEX idx_outbox_events_dispatch
    ON outbox_events(available_at, outbox_id)
    WHERE status = 'PENDING';

CREATE INDEX idx_outbox_events_expired_lease
    ON outbox_events(locked_until, outbox_id)
    WHERE status = 'PUBLISHING';

CREATE INDEX idx_outbox_events_published
    ON outbox_events(published_at, outbox_id)
    WHERE status = 'PUBLISHED';


-- Supports existing message pagination and bounded recent-context reads.
CREATE INDEX IF NOT EXISTS idx_messages_chat_active_latest
    ON messages(chat_id, message_id DESC)
    WHERE is_deleted = FALSE;
