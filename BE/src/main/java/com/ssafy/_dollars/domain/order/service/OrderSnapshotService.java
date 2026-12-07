package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.dto.response.OrderSnapshotResponse;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

@Service
public class OrderSnapshotService {

    private final OrderApprovalRepository approvalRepository;
    private final OrderRepository orderRepository;
    private final ChatRepository chatRepository;

    @Autowired
    public OrderSnapshotService(
            OrderApprovalRepository approvalRepository,
            OrderRepository orderRepository,
            ChatRepository chatRepository
    ) {
        this.approvalRepository = approvalRepository;
        this.orderRepository = orderRepository;
        this.chatRepository = chatRepository;
    }

    /** Compatibility constructor for focused tests that do not model Chat persistence. */
    public OrderSnapshotService(
            OrderApprovalRepository approvalRepository,
            OrderRepository orderRepository
    ) {
        this(approvalRepository, orderRepository, null);
    }

    @Transactional(readOnly = true)
    public OrderSnapshotResponse getByApprovalId(Long userId, String approvalId) {
        OrderApproval approval = approvalRepository.findByApprovalId(approvalId)
                .filter(candidate -> candidate.getUserId().equals(userId))
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
        Long chatId = approval.getChatId() == null || chatRepository == null ? null
                : chatRepository.findByIdAndUserIdAndDeletedFalse(approval.getChatId(), userId)
                .map(chat -> chat.getId())
                .orElse(null);
        return orderRepository.findByOrderApprovalId(approval.getId())
                .filter(order -> order.getUserId().equals(userId))
                .map(order -> OrderSnapshotResponse.from(approval, order, chatId))
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));
    }
}
