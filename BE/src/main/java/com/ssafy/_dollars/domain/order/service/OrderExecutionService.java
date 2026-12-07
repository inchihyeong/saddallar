package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.account.coordination.UserKisCoordinationException;
import com.ssafy._dollars.domain.account.coordination.UserKisOperationCoordinator;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderClient;
import com.ssafy._dollars.domain.order.dto.response.OrderExecutionResponse;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;

import java.util.Optional;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Supplier;

/** Coordinates reserve -> account validation -> committed dispatch authorization -> one external call. */
@Service
@Slf4j
public class OrderExecutionService {

    private final OrderExecutionTransactionService transactionService;
    private final DispatchAuthorizationTransactionService dispatchAuthorizationService;
    private final KisTokenRefreshService tokenRefreshService;
    private final KisOrderClient orderClient;
    private final UserKisOperationCoordinator coordinator;

    public OrderExecutionService(
            OrderExecutionTransactionService transactionService,
            DispatchAuthorizationTransactionService dispatchAuthorizationService,
            KisTokenRefreshService tokenRefreshService,
            KisOrderClient orderClient,
            UserKisOperationCoordinator coordinator
    ) {
        this.transactionService = transactionService;
        this.dispatchAuthorizationService = dispatchAuthorizationService;
        this.tokenRefreshService = tokenRefreshService;
        this.orderClient = orderClient;
        this.coordinator = coordinator;
    }

    public OrderExecutionResponse execute(Long userId, String approvalId) {
        OrderExecutionReservation reservation = transactionService.reserve(userId, approvalId);
        if (!reservation.callRequired()) {
            return reservation.response();
        }

        String accessToken;
        try {
            accessToken = tokenRefreshService.refresh(userId);
        } catch (RuntimeException exception) {
            logPreconditionFailure(reservation, approvalId, "TOKEN_ACQUISITION_FAILED", exception);
            return transactionService.failPrecondition(reservation.executionId(), "TOKEN_ACQUISITION_FAILED");
        }

        KisOrderClient.KisOrderRequest template = reservation.requestTemplate();
        KisOrderClient.KisOrderRequest request = new KisOrderClient.KisOrderRequest(
                template.tradingEnvironment(),
                accessToken,
                template.appKey(),
                template.secretKey(),
                template.accountNumber(),
                template.accountProductCode(),
                template.symbol(),
                template.side(),
                template.quantity(),
                template.orderType(),
                template.price()
        );

        AtomicBoolean authorizationCommitted = new AtomicBoolean(false);
        DispatchOutcome outcome;
        try {
            Optional<DispatchOutcome> coordinated = coordinator.execute(userId, () -> {
                if (!transactionService.isCurrentAccount(userId, reservation.executionId())) {
                    return DispatchOutcome.preconditionFailed("ACCOUNT_NOT_AVAILABLE");
                }

                DispatchAuthorizationResult authorization;
                try {
                    authorization = dispatchAuthorizationService.authorize(reservation.executionId());
                } catch (RuntimeException exception) {
                    log.atWarn()
                            .addKeyValue("event", "order_dispatch_authorization_ambiguous")
                            .addKeyValue("executionId", reservation.executionId())
                            .addKeyValue("approvalId", approvalId)
                            .addKeyValue("exception_type", exception.getClass().getSimpleName())
                            .log("Dispatch authorization commit outcome is unknown; KIS call will not run");
                    return DispatchOutcome.authorizationUncertain();
                }
                if (authorization != DispatchAuthorizationResult.GRANTED) {
                    return DispatchOutcome.authorizationDenied();
                }

                // The proxied REQUIRES_NEW transaction has committed before GRANTED is returned.
                authorizationCommitted.set(true);
                try {
                    return DispatchOutcome.httpResult(orderClient.placeOrder(request));
                } catch (RuntimeException exception) {
                    log.atWarn()
                            .addKeyValue("event", "order_execution_ambiguous")
                            .addKeyValue("executionId", reservation.executionId())
                            .addKeyValue("approvalId", approvalId)
                            .addKeyValue("exception_type", exception.getClass().getSimpleName())
                            .log("Order execution result is unknown after dispatch authorization");
                    return DispatchOutcome.httpResult(
                            KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS"));
                }
            });
            outcome = coordinated.orElseGet(() -> DispatchOutcome.preconditionFailed(
                    "ORDER_COORDINATION_UNAVAILABLE"));
        } catch (UserKisCoordinationException exception) {
            if (authorizationCommitted.get()) {
                log.atWarn()
                        .addKeyValue("event", "order_execution_ambiguous")
                        .addKeyValue("executionId", reservation.executionId())
                        .addKeyValue("approvalId", approvalId)
                        .addKeyValue("exception_type", exception.getClass().getSimpleName())
                        .log("User coordination failed after dispatch authorization");
                return transactionService.completeHttpResult(
                        reservation.executionId(),
                        KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS")
                );
            }
            logPreconditionFailure(reservation, approvalId, "ORDER_COORDINATION_UNAVAILABLE", exception);
            return transactionService.failPrecondition(
                    reservation.executionId(), "ORDER_COORDINATION_UNAVAILABLE");
        } catch (RuntimeException exception) {
            if (authorizationCommitted.get()) {
                log.atWarn()
                        .addKeyValue("event", "order_execution_ambiguous")
                        .addKeyValue("executionId", reservation.executionId())
                        .addKeyValue("approvalId", approvalId)
                        .addKeyValue("exception_type", exception.getClass().getSimpleName())
                        .log("Coordination failed after dispatch authorization");
                return transactionService.completeHttpResult(
                        reservation.executionId(),
                        KisOrderClient.KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS")
                );
            }
            logPreconditionFailure(reservation, approvalId, "DISPATCH_AUTHORIZATION_FAILED_BEFORE_CALL", exception);
            return transactionService.resolveAuthorizationFailure(reservation.executionId());
        }

        return switch (outcome.kind()) {
            case PRECONDITION_FAILED -> transactionService.failPrecondition(
                    reservation.executionId(), outcome.failureCode());
            case AUTHORIZATION_DENIED -> transactionService.currentResponse(reservation.executionId());
            case AUTHORIZATION_UNCERTAIN -> transactionService.resolveAuthorizationFailure(
                    reservation.executionId());
            case HTTP_RESULT -> transactionService.completeHttpResult(reservation.executionId(), outcome.result());
        };
    }

    private static void logPreconditionFailure(
            OrderExecutionReservation reservation,
            String approvalId,
            String reason,
            RuntimeException exception
    ) {
        log.atWarn()
                .addKeyValue("event", "order_execution_precondition_failed")
                .addKeyValue("executionId", reservation.executionId())
                .addKeyValue("approvalId", approvalId)
                .addKeyValue("reason", reason)
                .addKeyValue("exception_type", exception.getClass().getSimpleName())
                .log("Order execution precondition failed before dispatch");
    }

    private record DispatchOutcome(
            Kind kind,
            KisOrderClient.KisOrderResult result,
            String failureCode
    ) {
        private static DispatchOutcome httpResult(KisOrderClient.KisOrderResult result) {
            return new DispatchOutcome(Kind.HTTP_RESULT, result, null);
        }

        private static DispatchOutcome preconditionFailed(String failureCode) {
            return new DispatchOutcome(Kind.PRECONDITION_FAILED, null, failureCode);
        }

        private static DispatchOutcome authorizationDenied() {
            return new DispatchOutcome(Kind.AUTHORIZATION_DENIED, null, null);
        }

        private static DispatchOutcome authorizationUncertain() {
            return new DispatchOutcome(Kind.AUTHORIZATION_UNCERTAIN, null, null);
        }
    }

    private enum Kind {
        HTTP_RESULT,
        PRECONDITION_FAILED,
        AUTHORIZATION_DENIED,
        AUTHORIZATION_UNCERTAIN
    }
}
