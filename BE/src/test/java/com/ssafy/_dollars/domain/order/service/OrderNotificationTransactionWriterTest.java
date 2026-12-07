package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import org.junit.jupiter.api.Test;

import java.time.Instant;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;

class OrderNotificationTransactionWriterTest {

    @Test
    void marketSubmittedWritesOrderSystemMessageAndOutboxIdentity() {
        MessageRepository messages = mock(MessageRepository.class);
        OrderApprovalRepository approvals = mock(OrderApprovalRepository.class);
        OrderNotificationOutboxRepository outboxes = mock(OrderNotificationOutboxRepository.class);
        Order order = mock(Order.class);
        OrderApproval approval = mock(OrderApproval.class);
        Message message = mock(Message.class);

        given(order.getId()).willReturn(11L);
        given(order.getOrderApprovalId()).willReturn(22L);
        given(order.getUserId()).willReturn(7L);
        given(order.getStatus()).willReturn(OrderStatus.SUBMITTED);
        given(order.getStateVersion()).willReturn(1L);
        given(order.getNotificationBaselinedAt()).willReturn(Instant.parse("2026-09-22T01:00:00Z"));
        given(order.getOrderType()).willReturn(OrderType.MARKET);
        given(order.getSide()).willReturn(OrderSide.BUY);
        given(order.getStockName()).willReturn("삼성전자");
        given(order.getSymbol()).willReturn("005930");
        given(order.getRequestedQuantity()).willReturn(2L);
        given(order.getFilledQuantity()).willReturn(0L);
        given(order.getFilledNotional()).willReturn(0L);
        given(approval.getUserId()).willReturn(7L);
        given(approval.getApprovalId()).willReturn("approval-uuid");
        given(approval.getChatId()).willReturn(10L);
        given(message.getId()).willReturn(502L);
        given(approvals.findById(22L)).willReturn(Optional.of(approval));
        given(messages.findByBusinessKeyAndDeletedFalse("ORDER:11:SUBMITTED"))
                .willReturn(Optional.of(message));

        OrderNotificationTransactionWriter writer = new OrderNotificationTransactionWriter(
                true,
                messages,
                approvals,
                outboxes,
                new OrderNotificationPolicy(),
                new OrderSystemMessageFormatter(),
                new ObjectMapper()
        );

        writer.write(order, OrderStatus.SUBMITTING, 0L, Instant.parse("2026-09-23T01:00:00Z"));

        var captor = org.mockito.ArgumentCaptor.forClass(OrderNotificationOutbox.class);
        verify(outboxes).save(captor.capture());
        assertThat(captor.getValue().getPayload().path("chatId").asLong()).isEqualTo(10L);
        assertThat(captor.getValue().getPayload().path("messageId").asLong()).isEqualTo(502L);
        verify(messages).insertOrderSystemIfActive(
                eq(10L), eq(7L),
                eq("삼성전자 2주 시장가 매수 주문을 접수했어요. 체결 여부를 확인하고 있어요."),
                eq("ORDER:11:SUBMITTED"), any());
    }

    @Test
    void outboxPayloadCarriesApprovalIdAndMessageIdentity() {
        MessageRepository messages = mock(MessageRepository.class);
        OrderApprovalRepository approvals = mock(OrderApprovalRepository.class);
        OrderNotificationOutboxRepository outboxes = mock(OrderNotificationOutboxRepository.class);
        Order order = mock(Order.class);
        OrderApproval approval = mock(OrderApproval.class);
        Message message = mock(Message.class);

        given(order.getId()).willReturn(11L);
        given(order.getOrderApprovalId()).willReturn(22L);
        given(order.getUserId()).willReturn(7L);
        given(order.getStatus()).willReturn(OrderStatus.FILLED);
        given(order.getStateVersion()).willReturn(3L);
        given(order.getNotificationBaselinedAt()).willReturn(Instant.parse("2026-09-22T01:00:00Z"));
        given(order.getOrderType()).willReturn(OrderType.MARKET);
        given(order.getSide()).willReturn(OrderSide.BUY);
        given(order.getStockName()).willReturn("삼성전자");
        given(order.getSymbol()).willReturn("005930");
        given(order.getRequestedQuantity()).willReturn(2L);
        given(order.getFilledQuantity()).willReturn(2L);
        given(order.getFilledNotional()).willReturn(2374L);
        given(approval.getUserId()).willReturn(7L);
        given(approval.getApprovalId()).willReturn("approval-uuid");
        given(approval.getChatId()).willReturn(10L);
        given(message.getId()).willReturn(502L);
        given(approvals.findById(22L)).willReturn(Optional.of(approval));
        given(messages.findByBusinessKeyAndDeletedFalse("ORDER:11:FILLED"))
                .willReturn(Optional.of(message));

        OrderNotificationTransactionWriter writer = new OrderNotificationTransactionWriter(
                true,
                messages,
                approvals,
                outboxes,
                new OrderNotificationPolicy(),
                new OrderSystemMessageFormatter(),
                new ObjectMapper()
        );

        writer.write(order, OrderStatus.SUBMITTED, 2L, Instant.parse("2026-09-23T01:00:00Z"));

        var captor = org.mockito.ArgumentCaptor.forClass(OrderNotificationOutbox.class);
        verify(outboxes).save(captor.capture());
        assertThat(captor.getValue().getPayload().path("approvalId").asText()).isEqualTo("approval-uuid");
        assertThat(captor.getValue().getPayload().path("eventId").asText())
                .isEqualTo(captor.getValue().getEventId().toString());
        verify(messages).insertOrderSystemIfActive(
                eq(10L), eq(7L), any(), eq("ORDER:11:FILLED"), any());
    }
}
