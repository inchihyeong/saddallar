package com.ssafy._dollars.domain.order.entity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.PrePersist;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Getter;
import lombok.NoArgsConstructor;

import java.time.Instant;
import java.time.LocalDate;

@Entity
@Table(name = "broker_order_events")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class BrokerOrderEvent {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "broker_order_event_id")
    private Long id;

    @Column(name = "order_id")
    private Long orderId;

    @Column(name = "account_id", nullable = false)
    private Integer accountId;

    @Column(name = "environment", nullable = false, length = 8)
    private String environment;

    @Column(name = "broker_code", nullable = false, length = 20)
    private String brokerCode;

    @Column(name = "trade_date")
    private LocalDate tradeDate;

    @Column(name = "external_order_id", length = 40)
    private String externalOrderId;

    @Column(name = "original_external_order_id", length = 40)
    private String originalExternalOrderId;

    @Column(name = "symbol", length = 20)
    private String symbol;

    @Column(name = "tr_id", length = 32)
    private String trId;

    @Column(name = "parser_version", length = 32)
    private String parserVersion;

    @Column(name = "event_type", nullable = false, length = 64)
    private String eventType;

    @Column(name = "raw_receipt_code", length = 32)
    private String rawReceiptCode;

    @Column(name = "raw_execution_code", length = 32)
    private String rawExecutionCode;

    @Column(name = "raw_rejection_code", length = 32)
    private String rawRejectionCode;

    @Column(name = "order_quantity")
    private Long orderQuantity;

    @Column(name = "fill_quantity")
    private Long fillQuantity;

    @Column(name = "fill_price")
    private Long fillPrice;

    @Column(name = "broker_event_at")
    private Instant brokerEventAt;

    @Column(name = "event_fingerprint", length = 128)
    private String eventFingerprint;

    @Enumerated(EnumType.STRING)
    @Column(name = "processing_status", nullable = false, length = 16)
    private BrokerOrderEventStatus processingStatus;

    @Column(name = "processing_attempt_count", nullable = false)
    private Integer processingAttemptCount;

    @Column(name = "last_error_code", length = 64)
    private String lastErrorCode;

    @Column(name = "received_at", nullable = false, updatable = false)
    private Instant receivedAt;

    @Column(name = "processed_at")
    private Instant processedAt;

    @PrePersist
    private void setPersistenceDefaults() {
        if (processingStatus == null) {
            processingStatus = BrokerOrderEventStatus.PENDING;
        }
        if (processingAttemptCount == null) {
            processingAttemptCount = 0;
        }
        if (receivedAt == null) {
            receivedAt = Instant.now();
        }
    }
}
