package com.ssafy._dollars.domain.order.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.ssafy._dollars.domain.chat.entity.Message;
import com.ssafy._dollars.domain.chat.repository.MessageRepository;
import com.ssafy._dollars.domain.order.entity.Order;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.entity.OrderStatus;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.repository.OrderNotificationOutboxRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.UUID;

/** Writes order-system chat and durable SSE notifications in the caller's mutation transaction. */
@Service
public class OrderNotificationTransactionWriter {

    private final boolean writeEnabled;
    private final MessageRepository messageRepository;
    private final OrderApprovalRepository approvalRepository;
    private final OrderNotificationOutboxRepository outboxRepository;
    private final OrderNotificationPolicy policy;
    private final OrderSystemMessageFormatter formatter;
    private final ObjectMapper objectMapper;

    public OrderNotificationTransactionWriter(
            @Value("${ib.kis.order-notification.write-enabled:false}") boolean writeEnabled,
            MessageRepository messageRepository,
            OrderApprovalRepository approvalRepository,
            OrderNotificationOutboxRepository outboxRepository,
            OrderNotificationPolicy policy,
            OrderSystemMessageFormatter formatter,
            ObjectMapper objectMapper
    ) {
        this.writeEnabled = writeEnabled;
        this.messageRepository = messageRepository;
        this.approvalRepository = approvalRepository;
        this.outboxRepository = outboxRepository;
        this.policy = policy;
        this.formatter = formatter;
        this.objectMapper = objectMapper;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void write(
            Order order,
            OrderStatus previousStatus,
            long previousStateVersion,
            Instant now
    ) {
        if (!writeEnabled || order == null || now == null) {
            return;
        }
        if (order.getNotificationBaselinedAt() == null) {
            order.baselineNotifications(now);
            return;
        }

        OrderNotificationPolicy.Decision decision = policy.decide(
                previousStatus,
                previousStateVersion,
                order.getStatus(),
                order.getStateVersion(),
                order.getOrderType()
        );
        if (!decision.outboxRequired()) {
            return;
        }

        UUID eventId = UUID.randomUUID();
        OrderApproval approval = activeApproval(order);
        Long chatId = null;
        Long messageId = null;
        if (decision.chatRequired() && approval != null) {
            chatId = approval.getChatId();
            String businessKey = decision.businessKey(order.getId());
            LocalDateTime createdAt = LocalDateTime.ofInstant(now, ZoneOffset.UTC);
            messageRepository.insertOrderSystemIfActive(
                    chatId, order.getUserId(), formatter.format(order), businessKey, createdAt);
            messageId = messageRepository.findByBusinessKeyAndDeletedFalse(businessKey)
                    .map(Message::getId)
                    .orElse(null);
        }
        JsonNode payload = payload(order, approval == null ? null : approval.getApprovalId(), eventId, chatId, messageId);
        outboxRepository.save(OrderNotificationOutbox.pending(
                eventId,
                order.getId(),
                order.getUserId(),
                order.getStateVersion(),
                OrderNotificationOutbox.EVENT_TYPE_ORDER_STATE_CHANGED,
                OrderNotificationOutbox.PAYLOAD_VERSION,
                payload,
                now
        ));
    }

    private OrderApproval activeApproval(Order order) {
        if (order.getOrderApprovalId() == null) {
            return null;
        }
        return approvalRepository.findById(order.getOrderApprovalId())
                .filter(approval -> order.getUserId().equals(approval.getUserId()))
                .orElse(null);
    }

    private JsonNode payload(
            Order order,
            String approvalId,
            UUID eventId,
            Long chatId,
            Long messageId
    ) {
        ObjectNode node = objectMapper.createObjectNode();
        node.put("eventId", eventId.toString());
        node.put("orderId", order.getId());
        putNullable(node, "approvalId", approvalId);
        node.put("userId", order.getUserId());
        node.put("stateVersion", order.getStateVersion());
        node.put("eventType", OrderNotificationOutbox.EVENT_TYPE_ORDER_STATE_CHANGED);
        node.put("payloadVersion", OrderNotificationOutbox.PAYLOAD_VERSION);
        node.put("status", order.getStatus().name());
        node.put("requestedQuantity", order.getRequestedQuantity());
        node.put("filledQuantity", order.getFilledQuantity());
        putNullable(node, "brokerRemainingQuantity", order.getBrokerRemainingQuantity());
        putNullable(node, "brokerCanceledQuantity", order.getBrokerCanceledQuantity());
        node.put("filledNotional", order.getFilledNotional());
        putNullable(node, "averageFillPrice", order.getAverageFillPrice());
        node.put("side", order.getSide().name());
        node.put("orderType", order.getOrderType().name());
        putNullable(node, "chatId", chatId);
        putNullable(node, "messageId", messageId);
        return node;
    }

    private static void putNullable(ObjectNode node, String name, Object value) {
        if (value == null) {
            node.putNull(name);
        } else if (value instanceof String text) {
            node.put(name, text);
        } else if (value instanceof Long number) {
            node.put(name, number);
        } else if (value instanceof BigDecimal decimal) {
            node.put(name, decimal);
        }
    }
}
