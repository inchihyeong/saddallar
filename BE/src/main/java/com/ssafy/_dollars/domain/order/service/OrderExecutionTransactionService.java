package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderClient;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;
import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderExecutionStatus;
import com.ssafy._dollars.domain.order.entity.OrderFinalizationReason;
import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.ReconciliationTriggerReason;
import com.ssafy._dollars.domain.order.entity.ResolutionSource;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.springframework.beans.factory.annotation.Autowired;
import lombok.extern.slf4j.Slf4j;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.UUID;

/** Transaction-only part of execution. No external HTTP call is made here. */
@Service
@Slf4j
public class OrderExecutionTransactionService {

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;
    private static final String BROKER_CODE = "KIS";
    private static final String DISPATCH_AUTHORIZATION_FAILED_BEFORE_CALL =
            "DISPATCH_AUTHORIZATION_FAILED_BEFORE_CALL";

    private final OrderApprovalRepository orderApprovalRepository;
    private final OrderExecutionRepository orderExecutionRepository;
    private final OrderRepository orderRepository;
    private final OrderReconciliationJobRepository reconciliationJobRepository;
    private final AccountRepository accountRepository;
    private final CredentialEncryptionKeyRegistry keyRegistry;
    private final KisCredentialCrypto crypto;
    private final Clock clock;
    private final OrderNotificationTransactionWriter notificationWriter;

    @Autowired
    public OrderExecutionTransactionService(
            OrderApprovalRepository orderApprovalRepository,
            OrderExecutionRepository orderExecutionRepository,
            OrderRepository orderRepository,
            OrderReconciliationJobRepository reconciliationJobRepository,
            AccountRepository accountRepository,
            CredentialEncryptionKeyRegistry keyRegistry,
            KisCredentialCrypto crypto,
            Clock clock,
            OrderNotificationTransactionWriter notificationWriter
    ) {
        this.orderApprovalRepository = orderApprovalRepository;
        this.orderExecutionRepository = orderExecutionRepository;
        this.orderRepository = orderRepository;
        this.reconciliationJobRepository = reconciliationJobRepository;
        this.accountRepository = accountRepository;
        this.keyRegistry = keyRegistry;
        this.crypto = crypto;
        this.clock = clock;
        this.notificationWriter = notificationWriter;
    }

    /** Compatibility constructor for focused unit tests that do not enable notifications. */
    public OrderExecutionTransactionService(
            OrderApprovalRepository orderApprovalRepository,
            OrderExecutionRepository orderExecutionRepository,
            OrderRepository orderRepository,
            OrderReconciliationJobRepository reconciliationJobRepository,
            AccountRepository accountRepository,
            CredentialEncryptionKeyRegistry keyRegistry,
            KisCredentialCrypto crypto,
            Clock clock
    ) {
        this(orderApprovalRepository, orderExecutionRepository, orderRepository,
                reconciliationJobRepository, accountRepository, keyRegistry, crypto, clock, null);
    }

    @Transactional
    public OrderExecutionReservation reserve(Long userId, String approvalId) {
        OrderApproval approval = orderApprovalRepository.findOwnedByApprovalIdForUpdate(approvalId, userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        if (approval.getStatus() != ApprovalStatus.APPROVED) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_NOT_APPROVABLE);
        }

        OrderExecution existing = orderExecutionRepository.findByApprovalIdForUpdate(approvalId).orElse(null);
        if (existing != null) {
            return OrderExecutionReservation.existing(OrderExecutionResponse.from(existing));
        }

        Instant nowInstant = clock.instant();
        LocalDateTime now = LocalDateTime.ofInstant(nowInstant, ZoneOffset.UTC);
        if (approval.isExpired(now)) {
            throw new BusinessException(ErrorCode.ORDER_APPROVAL_EXPIRED);
        }

        Account account = accountRepository.findByUserId(userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        if (!approval.getEnvironment().toApiValue().equals(account.getTradingEnvironment())) {
            throw new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);
        }
        if (account.getEncryptionFormatVersion() == null
                || account.getEncryptionFormatVersion() != SUPPORTED_ENCRYPTION_FORMAT_VERSION) {
            throw new IllegalStateException("unsupported credential encryption format");
        }

        OrderExecution execution = OrderExecution.requested(
                UUID.randomUUID().toString(),
                approval.getApprovalId(),
                userId,
                account.getAccountId(),
                approval.getEnvironment().toApiValue(),
                BROKER_CODE,
                now
        );
        execution.markExecuting();
        try {
            orderExecutionRepository.saveAndFlush(execution);
        } catch (DataIntegrityViolationException exception) {
            log.atWarn()
                    .addKeyValue("event", "order_execution_conflict")
                    .addKeyValue("approvalId", approvalId)
                    .log("Execution reservation conflicted with another writer");
            throw new BusinessException(ErrorCode.ORDER_EXECUTION_CONFLICT);
        }

        Long requestedPrice = approval.getOrderType() == OrderType.MARKET
                ? null
                : approval.getPrice();
        Order order = Order.submitting(
                approval.getId(),
                execution.getId(),
                approval.getUserId(),
                account.getAccountId(),
                approval.getEnvironment().toApiValue(),
                BROKER_CODE,
                approval.getSymbol(),
                approval.getStockName(),
                approval.getSide(),
                approval.getOrderType(),
                approval.getQuantity().longValue(),
                requestedPrice,
                nowInstant
        );
        assertReservationIdentity(approval, execution, order);
        orderRepository.saveAndFlush(order);
        reconciliationJobRepository.saveAndFlush(OrderReconciliationJob.idleFor(order.getId(), nowInstant));

        CredentialSnapshot credentials = decryptCredentials(account);
        KisOrderClient.KisOrderRequest requestTemplate = new KisOrderClient.KisOrderRequest(
                approval.getEnvironment().toApiValue(),
                null,
                credentials.appKey(),
                credentials.secretKey(),
                credentials.accountNumber(),
                account.getAccountProductCode(),
                approval.getSymbol(),
                approval.getSide(),
                approval.getQuantity(),
                approval.getOrderType(),
                approval.getPrice()
        );
        log.atInfo()
                .addKeyValue("event", "order_execution_reserved")
                .addKeyValue("executionId", execution.getExecutionId())
                .addKeyValue("approvalId", approvalId)
                .addKeyValue("userId", userId)
                .log("Order execution reserved");
        return new OrderExecutionReservation(
                OrderExecutionResponse.from(execution),
                true,
                execution.getExecutionId(),
                requestTemplate
        );
    }

    @Transactional
    public OrderExecutionResponse completeHttpResult(
            String executionId,
            KisOrderClient.KisOrderResult result
    ) {
        OrderExecution executionIdentity = orderExecutionRepository.findByExecutionId(executionId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Order orderIdentity = orderRepository.findByOrderExecutionId(executionIdentity.getId())
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        OrderReconciliationJob job = reconciliationJobRepository.findByOrderIdForUpdate(orderIdentity.getId())
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Order order = orderRepository.findByOrderExecutionIdForUpdate(executionIdentity.getId())
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        OrderExecution execution = orderExecutionRepository.findByExecutionIdForUpdate(executionId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        KisOrderClient.KisOrderResult safeResult = result == null
                ? KisOrderClient.KisOrderResult.unknown("KIS_ORDER_EMPTY_RESULT")
                : result;
        Instant now = clock.instant();
        LocalDateTime legacySubmittedAt = LocalDateTime.ofInstant(now, ZoneOffset.UTC);

        OrderStatus previousStatus = order.getStatus();
        long previousStateVersion = order.getStateVersion();

        switch (safeResult.status()) {
            case SUBMITTED -> {
                if (!canResolveHttpSubmission(execution)) {
                    return OrderExecutionResponse.from(execution);
                }
                execution.resolveSubmitted(
                        safeResult.externalOrderId(), legacySubmittedAt, now, ResolutionSource.HTTP);
                order.markSubmitted(safeResult.externalOrderId(), now);
                job.trigger(ReconciliationTriggerReason.HTTP_SUBMITTED, now);
            }
            case BROKER_REJECTED -> {
                if (!canApplyBrokerRejection(execution, order)) {
                    return OrderExecutionResponse.from(execution);
                }
                execution.markBrokerRejected(safeResult.failureCode(), now);
                order.markRejected(null, now);
                job.stopAutomaticReconciliation(now);
            }
            case UNKNOWN -> {
                if (!canApplyUnknown(execution)) {
                    return OrderExecutionResponse.from(execution);
                }
                execution.markUnknown(safeResult.failureCode(), now);
                order.markUnknown(now);
                job.trigger(ReconciliationTriggerReason.HTTP_UNKNOWN, now);
            }
        }
        writeNotifications(order, previousStatus, previousStateVersion, now);
        log.atInfo()
                .addKeyValue("event", "order_execution_completed")
                .addKeyValue("executionId", executionId)
                .addKeyValue("status", execution.getStatus())
                .addKeyValue("failureCode", execution.getFailureCode())
                .log("Order execution state recorded");
        return OrderExecutionResponse.from(execution);
    }

    /** Records only failures known to have occurred before dispatch authorization. */
    @Transactional
    public OrderExecutionResponse failPrecondition(String executionId, String failureCode) {
        return resolvePrecondition(executionId, failureCode, false);
    }

    /** A CAS exception prevents the caller from reaching the external POST, even if its marker committed. */
    @Transactional
    public OrderExecutionResponse resolveAuthorizationFailure(String executionId) {
        return resolvePrecondition(executionId, DISPATCH_AUTHORIZATION_FAILED_BEFORE_CALL, true);
    }

    @Transactional(readOnly = true)
    public OrderExecutionResponse currentResponse(String executionId) {
        OrderExecution execution = orderExecutionRepository.findByExecutionId(executionId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        return OrderExecutionResponse.from(execution);
    }

    /**
     * Rechecks the account snapshot after the user coordination lock is held.
     * The read transaction ends before the caller invokes KIS.
     */
    @Transactional(readOnly = true)
    public boolean isCurrentAccount(Long userId, String executionId) {
        OrderExecution execution = orderExecutionRepository.findByExecutionId(executionId).orElse(null);
        if (execution == null || !userId.equals(execution.getUserId())) {
            return false;
        }
        return accountRepository.findByUserId(userId)
                .filter(account -> account.getAccountId().equals(execution.getAccountId()))
                .filter(account -> account.getTradingEnvironment().equals(execution.getEnvironment()))
                .isPresent();
    }

    private CredentialSnapshot decryptCredentials(Account account) {
        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        byte[] encryptedAppKey = account.getEncryptedAppKey();
        byte[] encryptedSecretKey = account.getEncryptedSecretKey();
        byte[] encryptedAccountNumber = account.getEncryptedAccountNumber();
        try {
            return new CredentialSnapshot(
                    crypto.decrypt(key, encryptedAppKey, account.getUserId(), account.getIbId(),
                            account.getTradingEnvironment(), account.getAccountProductCode(),
                            account.getEncryptionKeyId(), CredentialField.APP_KEY),
                    crypto.decrypt(key, encryptedSecretKey, account.getUserId(), account.getIbId(),
                            account.getTradingEnvironment(), account.getAccountProductCode(),
                            account.getEncryptionKeyId(), CredentialField.SECRET_KEY),
                    crypto.decrypt(key, encryptedAccountNumber, account.getUserId(), account.getIbId(),
                            account.getTradingEnvironment(), account.getAccountProductCode(),
                            account.getEncryptionKeyId(), CredentialField.ACCOUNT_NUMBER)
            );
        } finally {
            Arrays.fill(key, (byte) 0);
            Arrays.fill(encryptedAppKey, (byte) 0);
            Arrays.fill(encryptedSecretKey, (byte) 0);
            Arrays.fill(encryptedAccountNumber, (byte) 0);
        }
    }

    private OrderExecutionResponse resolvePrecondition(
            String executionId,
            String failureCode,
            boolean authorizationOutcomeAmbiguous
    ) {
        OrderExecution executionIdentity = orderExecutionRepository.findByExecutionId(executionId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Order orderIdentity = orderRepository.findByOrderExecutionId(executionIdentity.getId()).orElse(null);
        if (orderIdentity == null) {
            // Existing legacy executions without a lifecycle row are not backfilled here.
            return OrderExecutionResponse.from(executionIdentity);
        }
        Order order = orderRepository.findByOrderExecutionIdForUpdate(executionIdentity.getId()).orElse(null);
        OrderExecution execution = orderExecutionRepository.findByExecutionIdForUpdate(executionId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Instant now = clock.instant();
        if (order == null) {
            return OrderExecutionResponse.from(execution);
        }
        OrderStatus previousStatus = order.getStatus();
        long previousStateVersion = order.getStateVersion();
        if (authorizationOutcomeAmbiguous && execution.getDispatchAuthorizedAt() != null) {
            if (execution.markDispatchAbortedBeforeExternalCall(failureCode, now)) {
                order.markFailed(now);
            }
        } else if (execution.getDispatchAuthorizedAt() == null) {
            if (execution.markPreconditionFailed(failureCode, failureCode, now)) {
                order.markFailed(now);
            }
        }
        writeNotifications(order, previousStatus, previousStateVersion, now);
        return OrderExecutionResponse.from(execution);
    }

    private void writeNotifications(Order order, OrderStatus previousStatus, long previousStateVersion, Instant now) {
        if (notificationWriter != null) {
            notificationWriter.write(order, previousStatus, previousStateVersion, now);
        }
    }

    private static boolean canResolveHttpSubmission(OrderExecution execution) {
        return execution.getStatus() == OrderExecutionStatus.EXECUTING
                || execution.getStatus() == OrderExecutionStatus.UNKNOWN
                || execution.getStatus() == OrderExecutionStatus.SUBMITTED;
    }

    private static boolean canApplyBrokerRejection(OrderExecution execution, Order order) {
        boolean executionCanApply = execution.getStatus() == OrderExecutionStatus.EXECUTING
                || execution.getStatus() == OrderExecutionStatus.UNKNOWN
                || execution.getStatus() == OrderExecutionStatus.BROKER_REJECTED;
        boolean orderCanApply = order.getStatus() == OrderStatus.SUBMITTING
                || order.getStatus() == OrderStatus.UNKNOWN
                || (order.getStatus() == OrderStatus.REJECTED
                && order.getFinalizationReason() == OrderFinalizationReason.BROKER_REJECTED);
        return executionCanApply && orderCanApply;
    }

    private static boolean canApplyUnknown(OrderExecution execution) {
        return execution.getStatus() == OrderExecutionStatus.EXECUTING
                || execution.getStatus() == OrderExecutionStatus.UNKNOWN;
    }

    private static void assertReservationIdentity(
            OrderApproval approval,
            OrderExecution execution,
            Order order
    ) {
        if (!execution.getApprovalId().equals(approval.getApprovalId())
                || !execution.getUserId().equals(approval.getUserId())
                || !execution.getAccountId().equals(order.getAccountId())
                || !execution.getEnvironment().equals(order.getEnvironment())
                || !order.getUserId().equals(approval.getUserId())) {
            throw new IllegalStateException("order lifecycle reservation identity mismatch");
        }
    }

    private record CredentialSnapshot(String appKey, String secretKey, String accountNumber) {
    }
    
}
