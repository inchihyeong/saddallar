-- Flyway expand migration for Order Lifecycle v3.1
-- PostgreSQL 16
--
-- This migration is intentionally additive / compatibility-first.
-- Do NOT backfill new enum values here.
-- Do NOT rewrite legacy timestamps or order_approvals.broker_order_id here.
--
-- Safe rollout:
--   1) apply this expand migration
--   2) deploy readers that understand legacy + new enum/source values to every Pod
--   3) only then enable new writes

-- ---------------------------------------------------------------------------
-- 1. order_executions: allow new lifecycle states and add dispatch metadata.
-- ---------------------------------------------------------------------------

ALTER TABLE order_executions
    DROP CONSTRAINT ck_order_executions_status;

ALTER TABLE order_executions
    ALTER COLUMN status TYPE VARCHAR(32);

ALTER TABLE order_executions
    ADD CONSTRAINT ck_order_executions_status
        CHECK (
            status IN (
                'REQUESTED',
                'EXECUTING',
                'SUBMITTED',
                'PRECONDITION_FAILED',
                'BROKER_REJECTED',
                'REJECTED',
                'UNKNOWN'
            )
        );

ALTER TABLE order_executions
    ADD COLUMN dispatch_authorized_at TIMESTAMPTZ,
    ADD COLUMN resolved_at TIMESTAMPTZ,
    ADD COLUMN resolution_source VARCHAR(32),
    ADD COLUMN resolution_reason VARCHAR(64);

ALTER TABLE order_executions
    ADD CONSTRAINT ck_order_executions_resolution_source
        CHECK (
            resolution_source IS NULL
            OR resolution_source IN (
                'HTTP',
                'RECONCILIATION',
                'RECOVERY',
                'OPERATOR'
            )
        );

-- Existing requested_at/submitted_at TIMESTAMP columns are legacy and are
-- intentionally left unchanged in this migration.

-- ---------------------------------------------------------------------------
-- 2. messages: distinguish AI messages from backend-generated order messages.
-- ---------------------------------------------------------------------------

ALTER TABLE messages
    ADD COLUMN source VARCHAR(20),
    ADD COLUMN business_key VARCHAR(128);

ALTER TABLE messages
    ADD CONSTRAINT ck_messages_source
        CHECK (
            source IS NULL
            OR source IN ('USER', 'AI', 'ORDER_SYSTEM')
        );

CREATE UNIQUE INDEX uk_messages_business_key
    ON messages(business_key)
    WHERE business_key IS NOT NULL;

-- Supports:
--   WHERE chat_id = ?
--     AND is_deleted = FALSE
--     AND (source IS NULL OR source <> 'ORDER_SYSTEM')
--   ORDER BY message_id DESC
--   LIMIT ?
--
-- source=NULL legacy rows intentionally remain eligible for AI context.
CREATE INDEX idx_messages_chat_ai_context
    ON messages(chat_id, message_id DESC)
    WHERE is_deleted = FALSE
      AND (source IS NULL OR source <> 'ORDER_SYSTEM');

-- order_approvals.broker_order_id is a legacy compatibility field.
-- It is intentionally not dropped or modified here.
