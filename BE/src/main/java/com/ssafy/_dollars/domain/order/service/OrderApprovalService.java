package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.TradeEnvironment;
import com.ssafy._dollars.domain.order.guard.OrderGuard;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataAccessException;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.dao.TransientDataAccessException;
import org.springframework.stereotype.Service;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.CannotCreateTransactionException;

import java.math.BigDecimal;
import java.time.Clock;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.Collectors;

@Slf4j
@Service
public class OrderApprovalService {

    private static final String SAVE_FAILED_EVENT = "order_approval_save_failed";

    private final OrderApprovalRepository orderApprovalRepository;
    private final OrderExecutionRepository orderExecutionRepository;
    private final OrderRepository orderRepository;
    private final OrderGuard orderGuard;
    private final Clock clock;

    public OrderApprovalService(
            OrderApprovalRepository orderApprovalRepository,
            OrderExecutionRepository orderExecutionRepository,
            OrderRepository orderRepository,
            OrderGuard orderGuard
    ) {
        this(orderApprovalRepository, orderExecutionRepository, orderRepository, orderGuard, Clock.systemUTC());
    }

    @Autowired
    public OrderApprovalService(
            OrderApprovalRepository orderApprovalRepository,
            OrderExecutionRepository orderExecutionRepository,
            OrderRepository orderRepository,
            OrderGuard orderGuard,
            Clock clock
    ) {
        this.orderApprovalRepository = orderApprovalRepository;
        this.orderExecutionRepository = orderExecutionRepository;
        this.orderRepository = orderRepository;
        this.orderGuard = orderGuard;
        this.clock = clock;
    }

    public OrderApprovalResponse save(
            Long userId,
            Long chatId,
            Long messageId,
            OrderApprovalCommand command
    ) {
        OrderApproval existing = findByApprovalId(command.approvalId());
        if (existing != null) {
            OrderApproval requested = toEntity(userId, chatId, messageId, command);
            assertEquivalent(existing, requested);
            log.atInfo()
                    .addKeyValue("event", "order_approval_already_stored")
                    .addKeyValue("approvalId", command.approvalId())
                    .log("Approval already stored, keeping the first one");
            return OrderApprovalResponse.of(existing, now());
        }

        OrderApproval requested = toEntity(userId, chatId, messageId, command);
        OrderApproval approval = saveApproval(requested);
        supersedeOthers(chatId, approval.getApprovalId());

        log.atInfo()
                .addKeyValue("event", "order_approval_stored")
                .addKeyValue("approvalId", approval.getApprovalId())
                .addKeyValue("chatId", chatId)
                .addKeyValue("messageId", messageId)
                .addKeyValue("environment", approval.getEnvironment())
                .log("Order approval stored");

        return OrderApprovalResponse.of(approval, now());
    }

    @Transactional
    public OrderApprovalResponse approve(Long userId, String approvalId) {
        OrderApproval approval = findOwnedByApprovalIdForUpdate(approvalId, userId);
        LocalDateTime now = now();

        if (approval.getStatus() == ApprovalStatus.APPROVED) {
            return OrderApprovalResponse.of(approval, now);
        }
        if (approval.getStatus() != ApprovalStatus.READY) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_NOT_APPROVABLE);
        }
        if (approval.isExpired(now)) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_EXPIRED);
        }
        // 마지막 관문이다. 여기서 막히면 승인안은 READY 로 남아, 나중에 다시 누를 수 있다.
        orderGuard.check(approval);

        approval.approve();
        log.atInfo()
                .addKeyValue("event", "order_approval_approved")
                .addKeyValue("approvalId", approvalId)
                .addKeyValue("userId", userId)
                .log("Order approval reserved by user");
        return OrderApprovalResponse.of(approval, now);
    }

    @Transactional
    public OrderApprovalResponse decline(Long userId, String approvalId) {
        OrderApproval approval = findOwnedByApprovalIdForUpdate(approvalId, userId);
        LocalDateTime now = now();

        if (approval.getStatus() == ApprovalStatus.DECLINED) {
            return OrderApprovalResponse.of(approval, now);
        }
        if (approval.getStatus() != ApprovalStatus.READY) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_NOT_DECLINABLE);
        }
        if (approval.isExpired(now)) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_EXPIRED);
        }

        approval.decline();
        log.atInfo()
                .addKeyValue("event", "order_approval_declined")
                .addKeyValue("approvalId", approvalId)
                .addKeyValue("userId", userId)
                .log("Order approval declined by user");
        return OrderApprovalResponse.of(approval, now);
    }

    public Map<Long, OrderApprovalResponse> findByMessageIds(Collection<Long> messageIds) {
        if (messageIds.isEmpty()) {
            return Map.of();
        }

        LocalDateTime now = now();
        List<OrderApproval> approvals = findAllByMessageIds(messageIds);
        Map<String, OrderExecution> executions = approvals.isEmpty()
                ? Map.of()
                : orderExecutionRepository.findByApprovalIdIn(
                        approvals.stream().map(OrderApproval::getApprovalId).toList()
                ).stream().collect(Collectors.toMap(OrderExecution::getApprovalId, Function.identity()));
        // 체결 상태는 대사가 orders 에 적어 둔 값을 쓴다.
        Map<Long, Order> orders = approvals.isEmpty()
                ? Map.of()
                : orderRepository.findByOrderApprovalIdIn(
                        approvals.stream().map(OrderApproval::getId).toList()
                ).stream().collect(Collectors.toMap(Order::getOrderApprovalId, Function.identity()));

        return approvals.stream()
                .collect(Collectors.toMap(
                        OrderApproval::getMessageId,
                        approval -> OrderApprovalResponse.of(
                                approval, now,
                                executions.get(approval.getApprovalId()),
                                orders.get(approval.getId())),
                        (first, second) -> second
                ));
    }

    private OrderApproval toEntity(
            Long userId,
            Long chatId,
            Long messageId,
            OrderApprovalCommand command
    ) {
        OrderType orderType = parseOrderType(command.orderType());
        Long price = command.price();

        if (orderType == OrderType.LIMIT && (price == null || price < 1)) {
            throw rejected("LIMIT_PRICE_REQUIRED", command.approvalId());
        }
        if (orderType == OrderType.MARKET && price != null) {
            throw rejected("MARKET_PRICE_NOT_ALLOWED", command.approvalId());
        }

        return OrderApproval.builder()
                .approvalId(command.approvalId())
                .userId(userId)
                .chatId(chatId)
                .messageId(messageId)
                .environment(TradeEnvironment.from(command.env()))
                .symbol(command.symbol())
                .stockName(command.name() == null ? command.symbol() : command.name())
                .side(parseSide(command.side()))
                .quantity(command.qty())
                .orderType(orderType)
                .price(price)
                .estimatedAmount(command.estimatedAmount())
                .estimate(Boolean.TRUE.equals(command.isEstimate()))
                .referencePrice(command.referencePrice())
                .worstCaseAmount(command.worstCaseAmount())
                .fullSell(Boolean.TRUE.equals(command.isFullSell()))
                .profitLoss(command.profitLoss())
                .profitLossRate(command.profitLossRate())
                .warnings(command.warnings())
                .expiresAt(parseExpiresAt(command.expiresAt(), command.approvalId()))
                .build();
    }

    private OrderSide parseSide(String value) {
        try {
            return OrderSide.valueOf(value.trim().toUpperCase());
        } catch (IllegalArgumentException exception) {
            throw new BusinessException(ErrorCode.INVALID_INPUT);
        }
    }

    private OrderType parseOrderType(String value) {
        try {
            return OrderType.valueOf(value.trim().toUpperCase());
        } catch (IllegalArgumentException exception) {
            throw new BusinessException(ErrorCode.INVALID_INPUT);
        }
    }

    private LocalDateTime parseExpiresAt(String value, String approvalId) {
        try {
            return OffsetDateTime.parse(value)
                    .withOffsetSameInstant(ZoneOffset.UTC)
                    .toLocalDateTime();
        } catch (DateTimeParseException exception) {
            throw rejected("EXPIRES_AT_INVALID", approvalId);
        }
    }

    private OrderApproval findByApprovalId(String approvalId) {
        try {
            return orderApprovalRepository.findByApprovalId(approvalId).orElse(null);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private List<OrderApproval> findAllByMessageIds(Collection<Long> messageIds) {
        try {
            return orderApprovalRepository.findByMessageIdIn(messageIds);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private OrderApproval saveApproval(OrderApproval approval) {
        try {
            return orderApprovalRepository.saveAndFlush(approval);
        } catch (DataIntegrityViolationException exception) {
            // A PostgreSQL unique violation aborts the current transaction. Do
            // not attempt a SELECT reload here; the initial lookup already
            // handles the normal sequential idempotency path.
            log.atWarn()
                    .addKeyValue("event", "order_approval_conflict")
                    .addKeyValue("approvalId", approval.getApprovalId())
                    .addKeyValue("exception_type", exception.getClass().getSimpleName())
                    .log("Approval identifier insert raced with another writer");
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_CONFLICT);
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private void supersedeOthers(Long chatId, String keptApprovalId) {
        try {
            int superseded = orderApprovalRepository.supersedeOthers(
                    chatId,
                    keptApprovalId,
                    ApprovalStatus.SUPERSEDED,
                    now()
            );
            if (superseded > 0) {
                log.atInfo()
                        .addKeyValue("event", "order_approval_superseded")
                        .addKeyValue("chatId", chatId)
                        .addKeyValue("count", superseded)
                        .log("Previous approvals can no longer be used");
            }
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private BusinessException rejected(String reason, String approvalId) {
        log.atWarn()
                .addKeyValue("event", SAVE_FAILED_EVENT)
                .addKeyValue("reason", reason)
                .addKeyValue("approvalId", approvalId)
                .log("Order approval rejected");
        return new BusinessException(ErrorCode.INVALID_INPUT);
    }

    private BusinessException failure(String reason, RuntimeException exception, ErrorCode errorCode) {
        log.atError()
                .addKeyValue("event", SAVE_FAILED_EVENT)
                .addKeyValue("reason", reason)
                .addKeyValue("exception_type", exception.getClass().getSimpleName())
                .setCause(exception)
                .log("Order approval request failed");
        return new BusinessException(errorCode);
    }

    private OrderApproval findOwnedByApprovalIdForUpdate(String approvalId, Long userId) {
        try {
            return orderApprovalRepository.findOwnedByApprovalIdForUpdate(approvalId, userId)
                    .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        } catch (BusinessException exception) {
            throw exception;
        } catch (TransientDataAccessException
                 | DataAccessResourceFailureException
                 | CannotCreateTransactionException exception) {
            throw failure("DATABASE_UNAVAILABLE", exception, ErrorCode.SERVICE_UNAVAILABLE);
        } catch (DataAccessException exception) {
            throw failure("DATABASE_ERROR", exception, ErrorCode.INTERNAL_ERROR);
        }
    }

    private void assertEquivalent(OrderApproval stored, OrderApproval requested) {
        if (equivalent(stored, requested)) {
            return;
        }
        log.atWarn()
                .addKeyValue("event", "order_approval_conflict")
                .addKeyValue("approvalId", requested.getApprovalId())
                .log("Approval identifier was reused with different immutable content");
        throw new BusinessException(ErrorCode.ORDER_APPROVAL_CONFLICT);
    }

    private boolean equivalent(OrderApproval left, OrderApproval right) {
        return Objects.equals(left.getApprovalId(), right.getApprovalId())
                && Objects.equals(left.getUserId(), right.getUserId())
                && Objects.equals(left.getChatId(), right.getChatId())
                && Objects.equals(left.getMessageId(), right.getMessageId())
                && left.getEnvironment() == right.getEnvironment()
                && Objects.equals(left.getSymbol(), right.getSymbol())
                && Objects.equals(left.getStockName(), right.getStockName())
                && left.getSide() == right.getSide()
                && Objects.equals(left.getQuantity(), right.getQuantity())
                && left.getOrderType() == right.getOrderType()
                && Objects.equals(left.getPrice(), right.getPrice())
                && Objects.equals(left.getEstimatedAmount(), right.getEstimatedAmount())
                && left.isEstimate() == right.isEstimate()
                && Objects.equals(left.getReferencePrice(), right.getReferencePrice())
                && Objects.equals(left.getWorstCaseAmount(), right.getWorstCaseAmount())
                && left.isFullSell() == right.isFullSell()
                && Objects.equals(left.getProfitLoss(), right.getProfitLoss())
                && decimalEquals(left.getProfitLossRate(), right.getProfitLossRate())
                && Objects.equals(left.getWarnings(), right.getWarnings())
                && Objects.equals(left.getExpiresAt(), right.getExpiresAt());
    }

    private boolean decimalEquals(BigDecimal left, BigDecimal right) {
        return left == null ? right == null : right != null && left.compareTo(right) == 0;
    }

    // DB 시각은 UTC 로 저장한다. 시계에 어떤 시간대가 붙어 있어도 UTC 로 계산한다.
    private LocalDateTime now() {
        return LocalDateTime.ofInstant(clock.instant(), ZoneOffset.UTC);
    }
}
