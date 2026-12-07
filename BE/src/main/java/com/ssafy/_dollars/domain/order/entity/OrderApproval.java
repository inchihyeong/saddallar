package com.ssafy._dollars.domain.order.entity;

import com.ssafy._dollars.domain.order.converter.WarningListConverter;
import com.ssafy._dollars.global.entity.BaseTimeEntity;
import jakarta.persistence.Column;
import jakarta.persistence.Convert;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;

import java.math.BigDecimal;
import java.time.LocalDateTime;
import java.util.List;

@Entity
@Table(name = "order_approvals")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class OrderApproval extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "order_approval_id")
    private Long id;

    @Column(name = "approval_id", nullable = false, unique = true, length = 64)
    private String approvalId;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "chat_id", nullable = false)
    private Long chatId;

    @Column(name = "message_id", nullable = false)
    private Long messageId;

    @Enumerated(EnumType.STRING)
    @Column(name = "environment", nullable = false, length = 8)
    private TradeEnvironment environment;

    @Column(name = "symbol", nullable = false, length = 20)
    private String symbol;

    @Column(name = "stock_name", nullable = false, length = 50)
    private String stockName;

    @Enumerated(EnumType.STRING)
    @Column(name = "side", nullable = false, length = 8)
    private OrderSide side;

    @Column(name = "quantity", nullable = false)
    private Integer quantity;

    @Enumerated(EnumType.STRING)
    @Column(name = "order_type", nullable = false, length = 8)
    private OrderType orderType;

    @Column(name = "price")
    private Long price;

    @Column(name = "estimated_amount", nullable = false)
    private Long estimatedAmount;

    @Column(name = "is_estimate", nullable = false)
    private boolean estimate;

    @Column(name = "reference_price")
    private Long referencePrice;

    @Column(name = "worst_case_amount")
    private Long worstCaseAmount;

    @Column(name = "is_full_sell", nullable = false)
    private boolean fullSell;

    @Column(name = "profit_loss")
    private Long profitLoss;

    @Column(name = "profit_loss_rate")
    private BigDecimal profitLossRate;

    @Convert(converter = WarningListConverter.class)
    @Column(name = "warnings", nullable = false, columnDefinition = "TEXT")
    private List<String> warnings;

    @Column(name = "expires_at", nullable = false)
    private LocalDateTime expiresAt;

    @Enumerated(EnumType.STRING)
    @Column(name = "status", nullable = false, length = 20)
    private ApprovalStatus status;

    @Column(name = "broker_order_id", length = 40)
    private String brokerOrderId;

    @Builder
    private OrderApproval(
            String approvalId,
            Long userId,
            Long chatId,
            Long messageId,
            TradeEnvironment environment,
            String symbol,
            String stockName,
            OrderSide side,
            Integer quantity,
            OrderType orderType,
            Long price,
            Long estimatedAmount,
            boolean estimate,
            Long referencePrice,
            Long worstCaseAmount,
            boolean fullSell,
            Long profitLoss,
            BigDecimal profitLossRate,
            List<String> warnings,
            LocalDateTime expiresAt
    ) {
        this.approvalId = approvalId;
        this.userId = userId;
        this.chatId = chatId;
        this.messageId = messageId;
        this.environment = environment;
        this.symbol = symbol;
        this.stockName = stockName;
        this.side = side;
        this.quantity = quantity;
        this.orderType = orderType;
        this.price = price;
        this.estimatedAmount = estimatedAmount;
        this.estimate = estimate;
        this.referencePrice = referencePrice;
        this.worstCaseAmount = worstCaseAmount;
        this.fullSell = fullSell;
        this.profitLoss = profitLoss;
        this.profitLossRate = profitLossRate;
        this.warnings = warnings == null ? List.of() : List.copyOf(warnings);
        this.expiresAt = expiresAt;
        this.status = ApprovalStatus.READY;
    }

    public boolean isExpired(LocalDateTime now) {
        return !expiresAt.isAfter(now);
    }

    public void approve() {
        if (status != ApprovalStatus.READY) {
            throw new IllegalStateException("only READY approval can be approved");
        }
        this.status = ApprovalStatus.APPROVED;
    }

    public void decline() {
        if (status != ApprovalStatus.READY) {
            throw new IllegalStateException("only READY approval can be declined");
        }
        this.status = ApprovalStatus.DECLINED;
    }

    public ApprovalStatus displayStatus(LocalDateTime now) {
        if (status == ApprovalStatus.READY && isExpired(now)) {
            return ApprovalStatus.EXPIRED;
        }
        return status;
    }
}
