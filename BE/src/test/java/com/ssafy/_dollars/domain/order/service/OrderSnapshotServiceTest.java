package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.domain.chat.entity.Chat;
import com.ssafy._dollars.domain.chat.repository.ChatRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;

@ExtendWith(MockitoExtension.class)
class OrderSnapshotServiceTest {

    @Mock
    private OrderApprovalRepository approvalRepository;

    @Mock
    private OrderRepository orderRepository;

    @Mock
    private ChatRepository chatRepository;

    @Test
    void returnsLatestDbSnapshotForTheOwningUser() {
        OrderApproval approval = mock(OrderApproval.class);
        Order order = mock(Order.class);
        given(approval.getUserId()).willReturn(7L);
        given(approval.getId()).willReturn(22L);
        given(approval.getApprovalId()).willReturn("approval-1");
        given(approval.getChatId()).willReturn(31L);
        Chat chat = mock(Chat.class);
        given(chat.getId()).willReturn(31L);
        given(order.getId()).willReturn(11L);
        given(order.getUserId()).willReturn(7L);
        given(orderRepository.findByOrderApprovalId(22L)).willReturn(Optional.of(order));
        given(approvalRepository.findByApprovalId("approval-1")).willReturn(Optional.of(approval));
        given(chatRepository.findByIdAndUserIdAndDeletedFalse(31L, 7L)).willReturn(Optional.of(chat));

        var response = new OrderSnapshotService(approvalRepository, orderRepository, chatRepository)
                .getByApprovalId(7L, "approval-1");
        OrderSnapshotResponseAssertions.assertSnapshot(response, "approval-1");
        assertThat(response.chatId()).isEqualTo(31L);
    }

    @Test
    void softDeletedOrMissingChatReturnsNullChatIdWithoutBlockingOrderSnapshot() {
        OrderApproval approval = mock(OrderApproval.class);
        Order order = mock(Order.class);
        given(approval.getUserId()).willReturn(7L);
        given(approval.getId()).willReturn(22L);
        given(approval.getApprovalId()).willReturn("approval-1");
        given(approval.getChatId()).willReturn(31L);
        given(order.getUserId()).willReturn(7L);
        given(order.getId()).willReturn(11L);
        given(approvalRepository.findByApprovalId("approval-1")).willReturn(Optional.of(approval));
        given(orderRepository.findByOrderApprovalId(22L)).willReturn(Optional.of(order));
        given(chatRepository.findByIdAndUserIdAndDeletedFalse(31L, 7L)).willReturn(Optional.empty());

        var response = new OrderSnapshotService(approvalRepository, orderRepository, chatRepository)
                .getByApprovalId(7L, "approval-1");

        assertThat(response.orderId()).isEqualTo(11L);
        assertThat(response.chatId()).isNull();
    }

    @Test
    void doesNotExposeAnotherUsersApproval() {
        OrderApproval approval = mock(OrderApproval.class);
        given(approval.getUserId()).willReturn(8L);
        given(approvalRepository.findByApprovalId("approval-1")).willReturn(Optional.of(approval));

        assertThatThrownBy(() -> new OrderSnapshotService(approvalRepository, orderRepository)
                .getByApprovalId(7L, "approval-1"))
                .isInstanceOf(BusinessException.class);
    }

    private static final class OrderSnapshotResponseAssertions {
        private static void assertSnapshot(
                com.ssafy._dollars.domain.order.dto.response.OrderSnapshotResponse response,
                String approvalId
        ) {
            assertThat(response.approvalId()).isEqualTo(approvalId);
            assertThat(response.orderId()).isEqualTo(11L);
        }
    }
}
