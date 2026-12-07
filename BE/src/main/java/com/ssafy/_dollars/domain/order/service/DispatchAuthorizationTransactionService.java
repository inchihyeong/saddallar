package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;

/** Atomically claims the sole right to dispatch one ORDER_CASH request. */
@Service
public class DispatchAuthorizationTransactionService {

    private final OrderExecutionRepository orderExecutionRepository;
    private final Clock clock;

    public DispatchAuthorizationTransactionService(
            OrderExecutionRepository orderExecutionRepository,
            Clock clock
    ) {
        this.orderExecutionRepository = orderExecutionRepository;
        this.clock = clock;
    }

    /**
     * The transaction commits before this proxied method returns to its caller.
     * A caller may perform the external POST only after receiving GRANTED.
     */
    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public DispatchAuthorizationResult authorize(String executionId) {
        int updated = orderExecutionRepository.authorizeDispatch(executionId, clock.instant());
        return updated == 1 ? DispatchAuthorizationResult.GRANTED : DispatchAuthorizationResult.DENIED;
    }
}
