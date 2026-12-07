CREATE TABLE order_approvals (
    order_approval_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    approval_id VARCHAR(64) NOT NULL UNIQUE,
    user_id BIGINT NOT NULL,
    chat_id BIGINT NOT NULL,
    message_id BIGINT NOT NULL,
    environment VARCHAR(8) NOT NULL,
    symbol VARCHAR(20) NOT NULL,
    stock_name VARCHAR(50) NOT NULL,
    side VARCHAR(8) NOT NULL,
    quantity INT NOT NULL,
    order_type VARCHAR(8) NOT NULL,
    price BIGINT,
    estimated_amount BIGINT NOT NULL,
    is_estimate BOOLEAN NOT NULL DEFAULT FALSE,
    reference_price BIGINT,
    worst_case_amount BIGINT,
    is_full_sell BOOLEAN NOT NULL DEFAULT FALSE,
    profit_loss BIGINT,
    profit_loss_rate NUMERIC(10, 4),
    warnings TEXT NOT NULL DEFAULT '[]',
    expires_at TIMESTAMP NOT NULL,
    status VARCHAR(20) NOT NULL,
    broker_order_id VARCHAR(40),
    created_at TIMESTAMP NOT NULL,
    updated_at TIMESTAMP NOT NULL,
    CONSTRAINT fk_order_approvals_message FOREIGN KEY (message_id) REFERENCES messages (message_id)
        ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE INDEX idx_order_approvals_message ON order_approvals (message_id);
CREATE INDEX idx_order_approvals_chat ON order_approvals (chat_id, status);
