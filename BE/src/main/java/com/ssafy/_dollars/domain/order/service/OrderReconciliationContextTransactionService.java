package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderReconciliationJobRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import jakarta.persistence.EntityNotFoundException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/** Short, read-only transaction that prepares a credential-free broker inquiry context. */
@Service
public class OrderReconciliationContextTransactionService {

    private final OrderReconciliationJobRepository jobRepository;
    private final OrderRepository orderRepository;
    private final OrderExecutionRepository executionRepository;

    public OrderReconciliationContextTransactionService(
            OrderReconciliationJobRepository jobRepository,
            OrderRepository orderRepository,
            OrderExecutionRepository executionRepository
    ) {
        this.jobRepository = jobRepository;
        this.orderRepository = orderRepository;
        this.executionRepository = executionRepository;
    }

    @Transactional(propagation = Propagation.REQUIRES_NEW)
    public ReconciliationContextPreparation prepare(ClaimedReconciliationJob claim) {
        OrderReconciliationJob job = jobRepository.findByOrderIdForUpdate(claim.orderId())
                .orElseThrow(() -> new EntityNotFoundException("reconciliation job not found"));
        if (!job.isClaimedBy(claim.claimToken())) {
            return new ReconciliationContextPreparation.StaleClaim(claim.orderId());
        }

        // Keep the lifecycle lock order: Job -> Order -> Execution.
        Order order = orderRepository.findByIdForUpdate(claim.orderId())
                .orElseThrow(() -> new EntityNotFoundException("order not found"));
        OrderExecution execution = executionRepository.findByIdForUpdate(order.getOrderExecutionId())
                .orElseThrow(() -> new EntityNotFoundException("order execution not found"));
        return new ReconciliationContextPreparation.Prepared(ReconciliationContext.from(order, execution));
    }
}
