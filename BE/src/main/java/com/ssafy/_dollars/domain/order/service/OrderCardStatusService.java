package com.ssafy._dollars.domain.order.service;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.ZoneOffset;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderExecution;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.RequiredArgsConstructor;

/**
 * 주문 카드가 보여 줄 현재 상태를 읽는다.
 *
 * <p>증권사에는 묻지 않는다. 체결 상태는 대사(reconciliation)가 orders 에 적어 둔 값을 그대로 쓴다.</p>
 */
@Service
@RequiredArgsConstructor
public class OrderCardStatusService {

    private final OrderApprovalRepository orderApprovalRepository;
    private final OrderExecutionRepository orderExecutionRepository;
    private final OrderRepository orderRepository;
    private final Clock clock;

    @Transactional(readOnly = true)
    public OrderApprovalResponse read(Long userId, String approvalId) {
        OrderApproval approval = orderApprovalRepository.findByApprovalId(approvalId)
                .filter(found -> found.getUserId().equals(userId))
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        OrderExecution execution = orderExecutionRepository.findByApprovalId(approvalId).orElse(null);
        Order order = orderRepository.findByOrderApprovalId(approval.getId()).orElse(null);

        return OrderApprovalResponse.of(
                approval, LocalDateTime.ofInstant(clock.instant(), ZoneOffset.UTC), execution, order);
    }
}
