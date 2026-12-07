package com.ssafy._dollars.domain.order;

import com.ssafy._dollars.domain.order.repository.BrokerOrderEventRepository;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.condition.EnabledIfEnvironmentVariable;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.ActiveProfiles;

import java.time.LocalDateTime;
import java.util.UUID;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import org.springframework.dao.DataIntegrityViolationException;

/** PostgreSQL Flyway/JPA contract test. Run against a disposable migrated database. */
@SpringBootTest
@ActiveProfiles("postgres-smoke")
@EnabledIfEnvironmentVariable(named = "TEST_POSTGRES_URL", matches = ".+")
class OrderLifecycleSchemaPostgresIntegrationTest {

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Autowired
    private OrderRepository orderRepository;

    @Autowired
    private OrderReconciliationJobRepository reconciliationJobRepository;

    @Autowired
    private BrokerOrderEventRepository brokerOrderEventRepository;

    @Autowired
    private OrderNotificationOutboxRepository notificationOutboxRepository;

    private Long fixtureUserId;
    private Long fixtureChatId;
    private Long fixtureMessageId;
    private Long fixtureOrderApprovalId;
    private String fixtureApprovalId;
    private String fixtureExecutionId;
    private Long fixtureOrderId;

    @AfterEach
    void cleanConstraintFixture() {
        if (fixtureOrderId != null) jdbcTemplate.update("delete from orders where order_id = ?", fixtureOrderId);
        if (fixtureExecutionId != null) jdbcTemplate.update("delete from order_executions where execution_id = ?", fixtureExecutionId);
        if (fixtureApprovalId != null) jdbcTemplate.update("delete from order_approvals where approval_id = ?", fixtureApprovalId);
        if (fixtureMessageId != null) jdbcTemplate.update("delete from messages where message_id = ?", fixtureMessageId);
        if (fixtureChatId != null) jdbcTemplate.update("delete from chats where chat_id = ?", fixtureChatId);
        if (fixtureUserId != null) jdbcTemplate.update("delete from users where user_id = ?", fixtureUserId);
    }

    @Test
    void lifecycleRepositoriesAreMappedToTheFlywayManagedSchema() {
        assertThat(orderRepository).isNotNull();
        assertThat(reconciliationJobRepository).isNotNull();
        assertThat(brokerOrderEventRepository).isNotNull();
        assertThat(notificationOutboxRepository).isNotNull();

        assertThat(tableExists("orders")).isTrue();
        assertThat(tableExists("order_reconciliation_jobs")).isTrue();
        assertThat(tableExists("broker_order_events")).isTrue();
        assertThat(tableExists("order_notification_outbox")).isTrue();
    }

    @Test
    void lifecycleIndexesAndStateShapeConstraintsMatchTheContract() {
        assertThat(indexDefinition("uk_messages_business_key"))
                .contains("UNIQUE INDEX")
                .contains("WHERE (business_key IS NOT NULL)");
        assertThat(indexIsUnique("idx_broker_order_events_fingerprint")).isFalse();

        assertThat(columnIsNullable("messages", "source")).isTrue();
        assertThat(columnIsNullable("messages", "business_key")).isTrue();

        assertThat(foreignKeyExists("orders", "accounts")).isFalse();
        assertThat(foreignKeyExists("broker_order_events", "accounts")).isFalse();

        assertThat(constraintDefinition("ck_orders_requested_price"))
                .contains("MARKET")
                .contains("LIMIT")
                .contains("requested_price");
        assertThat(constraintDefinition("ck_orders_status"))
                .contains("SUBMITTING")
                .contains("PARTIALLY_FILLED")
                .contains("UNKNOWN");
        assertThat(constraintDefinition("ck_order_reconciliation_jobs_claim_shape"))
                .contains("RUNNING")
                .contains("claim_token")
                .contains("lease_until");
        assertThat(constraintDefinition("ck_order_notification_outbox_state_shape"))
                .contains("PUBLISHING")
                .contains("claim_token")
                .contains("locked_by")
                .contains("locked_until");

        assertThat(columnDataType("orders", "environment")).isEqualTo("character varying");
        assertThat(columnDataType("orders", "created_at")).isEqualTo("timestamp with time zone");
        assertThat(columnDataType("order_executions", "requested_at")).isEqualTo("timestamp without time zone");
        assertThat(columnDataType("orders", "broker_canceled_quantity")).isEqualTo("bigint");
        assertThat(columnIsNullable("orders", "broker_canceled_quantity")).isTrue();
        assertThat(constraintDefinition("ck_orders_broker_canceled_quantity"))
                .contains("broker_canceled_quantity")
                .contains("filled_quantity");
    }

    @Test
    void brokerCanceledQuantityConstraintPreservesNullAndValidPartialCancellation() {
        long orderId = insertOrderFixture();
        assertThat(nullableLong("select broker_canceled_quantity from orders where order_id = ?", orderId)).isNull();

        jdbcTemplate.update("update orders set broker_canceled_quantity = 0 where order_id = ?", orderId);
        assertThat(nullableLong("select broker_canceled_quantity from orders where order_id = ?", orderId)).isZero();

        assertRejectedCancellationUpdate(orderId, -1L, 0L, "CANCELED");
        assertRejectedCancellationUpdate(orderId, 11L, 0L, "CANCELED");
        assertRejectedCancellationUpdate(orderId, 7L, 4L, "CANCELED");

        jdbcTemplate.update("update orders set filled_quantity = 3, broker_canceled_quantity = 7, " +
                "status = 'CANCELED' where order_id = ?", orderId);
        assertThat(jdbcTemplate.queryForObject("select filled_quantity from orders where order_id = ?", Long.class, orderId))
                .isEqualTo(3L);
        assertThat(nullableLong("select broker_canceled_quantity from orders where order_id = ?", orderId))
                .isEqualTo(7L);
    }

    private long insertOrderFixture() {
        LocalDateTime now = LocalDateTime.now();
        String suffix = UUID.randomUUID().toString();
        fixtureApprovalId = "order-schema-" + suffix;
        fixtureExecutionId = UUID.randomUUID().toString();
        fixtureUserId = jdbcTemplate.queryForObject(
                "insert into users(provider, provider_user_id, user_name, role, created_at, updated_at) " +
                        "values ('GOOGLE', ?, 'Order schema test', 'USER', ?, ?) returning user_id",
                Long.class, "order-schema-" + suffix, now, now);
        fixtureChatId = jdbcTemplate.queryForObject(
                "insert into chats(user_id, chat_title, created_at, updated_at, is_deleted) " +
                        "values (?, 'Order schema test', ?, ?, false) returning chat_id",
                Long.class, fixtureUserId, now, now);
        fixtureMessageId = jdbcTemplate.queryForObject(
                "insert into messages(chat_id, role, content, created_at, updated_at, is_deleted) " +
                        "values (?, 'ASSISTANT', 'Order schema test', ?, ?, false) returning message_id",
                Long.class, fixtureChatId, now, now);
        fixtureOrderApprovalId = jdbcTemplate.queryForObject(
                "insert into order_approvals(approval_id, user_id, chat_id, message_id, environment, " +
                        "symbol, stock_name, side, quantity, order_type, price, estimated_amount, is_estimate, " +
                        "reference_price, worst_case_amount, is_full_sell, profit_loss, profit_loss_rate, warnings, " +
                        "expires_at, status, created_at, updated_at) values (?, ?, ?, ?, 'DEMO', '005930', 'Test', " +
                        "'BUY', 10, 'LIMIT', 100, 1000, false, 100, null, false, null, null, '[]', ?, 'APPROVED', ?, ?) " +
                        "returning order_approval_id",
                Long.class, fixtureApprovalId, fixtureUserId, fixtureChatId, fixtureMessageId,
                now.plusMinutes(10), now, now);
        jdbcTemplate.update(
                "insert into order_executions(execution_id, approval_id, user_id, account_id, environment, " +
                        "broker_code, status, requested_at, created_at, updated_at) " +
                        "values (?, ?, ?, 7, 'demo', 'KIS', 'SUBMITTED', ?, ?, ?)",
                fixtureExecutionId, fixtureApprovalId, fixtureUserId, now, now, now);
        fixtureOrderId = jdbcTemplate.queryForObject(
                "insert into orders(order_approval_id, order_execution_id, user_id, account_id, environment, " +
                        "broker_code, symbol, stock_name, side, order_type, requested_quantity, requested_price, " +
                        "filled_quantity, filled_notional, status, state_version, jpa_version, created_at, updated_at) " +
                        "values (?, (select order_execution_id from order_executions where execution_id = ?), ?, 7, " +
                        "'demo', 'KIS', '005930', 'Test', 'BUY', 'LIMIT', 10, 100, 0, 0, 'SUBMITTED', 0, 0, ?, ?) " +
                        "returning order_id",
                Long.class, fixtureOrderApprovalId, fixtureExecutionId, fixtureUserId, now, now);
        return fixtureOrderId;
    }

    private void assertRejectedCancellationUpdate(long orderId, long canceled, long filled, String status) {
        assertThatThrownBy(() -> jdbcTemplate.update(
                "update orders set broker_canceled_quantity = ?, filled_quantity = ?, status = ? where order_id = ?",
                canceled, filled, status, orderId))
                .isInstanceOf(DataIntegrityViolationException.class);
    }

    private Long nullableLong(String sql, Object parameter) {
        return jdbcTemplate.queryForObject(sql, Long.class, parameter);
    }

    private boolean tableExists(String tableName) {
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT EXISTS (SELECT 1 FROM information_schema.tables " +
                        "WHERE table_schema = current_schema() AND table_name = ?)",
                Boolean.class,
                tableName
        ));
    }

    private String indexDefinition(String indexName) {
        return jdbcTemplate.queryForObject(
                "SELECT indexdef FROM pg_indexes WHERE schemaname = current_schema() AND indexname = ?",
                String.class,
                indexName
        );
    }

    private boolean indexIsUnique(String indexName) {
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT i.indisunique FROM pg_index i " +
                        "JOIN pg_class c ON c.oid = i.indexrelid " +
                        "JOIN pg_namespace n ON n.oid = c.relnamespace " +
                        "WHERE n.nspname = current_schema() AND c.relname = ?",
                Boolean.class,
                indexName
        ));
    }

    private boolean columnIsNullable(String tableName, String columnName) {
        return "YES".equals(jdbcTemplate.queryForObject(
                "SELECT is_nullable FROM information_schema.columns " +
                        "WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
                String.class,
                tableName,
                columnName
        ));
    }

    private boolean foreignKeyExists(String tableName, String referencedTable) {
        return Boolean.TRUE.equals(jdbcTemplate.queryForObject(
                "SELECT EXISTS (" +
                        "SELECT 1 FROM pg_constraint c " +
                        "JOIN pg_class source ON source.oid = c.conrelid " +
                        "JOIN pg_class target ON target.oid = c.confrelid " +
                        "JOIN pg_namespace n ON n.oid = source.relnamespace " +
                        "WHERE c.contype = 'f' AND n.nspname = current_schema() " +
                        "AND source.relname = ? AND target.relname = ?)",
                Boolean.class,
                tableName,
                referencedTable
        ));
    }

    private String constraintDefinition(String constraintName) {
        return jdbcTemplate.queryForObject(
                "SELECT pg_get_constraintdef(c.oid) FROM pg_constraint c " +
                        "JOIN pg_namespace n ON n.oid = c.connamespace " +
                        "WHERE n.nspname = current_schema() AND c.conname = ?",
                String.class,
                constraintName
        );
    }

    private String columnDataType(String tableName, String columnName) {
        return jdbcTemplate.queryForObject(
                "SELECT data_type FROM information_schema.columns " +
                        "WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
                String.class,
                tableName,
                columnName
        );
    }
}
