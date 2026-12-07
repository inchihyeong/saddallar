CREATE TABLE order_executions (
    order_execution_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    execution_id VARCHAR(36) NOT NULL UNIQUE,
    approval_id VARCHAR(64) NOT NULL UNIQUE,
    user_id BIGINT NOT NULL,
    account_id INTEGER NOT NULL,
    environment VARCHAR(8) NOT NULL,
    broker_code VARCHAR(20) NOT NULL,
    status VARCHAR(16) NOT NULL,
    external_order_id VARCHAR(40),
    failure_code VARCHAR(64),
    requested_at TIMESTAMP NOT NULL,
    submitted_at TIMESTAMP,
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT ck_order_executions_status
        CHECK (status IN ('REQUESTED', 'EXECUTING', 'SUBMITTED', 'REJECTED', 'UNKNOWN')),
    CONSTRAINT fk_order_executions_approval FOREIGN KEY (approval_id)
        REFERENCES order_approvals (approval_id)
        ON DELETE RESTRICT ON UPDATE CASCADE,
    CONSTRAINT fk_order_executions_user FOREIGN KEY (user_id)
        REFERENCES users (user_id)
        ON DELETE RESTRICT ON UPDATE CASCADE
);

CREATE INDEX idx_order_executions_user ON order_executions (user_id);
CREATE INDEX idx_order_executions_status ON order_executions (status);
-- account_id is an immutable account identifier snapshot from execution time.
-- It intentionally has no foreign key so account disconnect can remove the
-- current account row without deleting or blocking historical executions.
CREATE INDEX idx_order_executions_account ON order_executions (account_id);
