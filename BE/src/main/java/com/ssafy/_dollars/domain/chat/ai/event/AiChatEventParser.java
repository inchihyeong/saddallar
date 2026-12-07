package com.ssafy._dollars.domain.chat.ai.event;

import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.format.DateTimeParseException;
import java.math.BigDecimal;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.constant.AiEventProducers;
import com.ssafy._dollars.domain.chat.constant.AiEventTypes;
import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.ObjectMapper;

@Component
@RequiredArgsConstructor
public class AiChatEventParser {

    private static final int SUPPORTED_EVENT_VERSION = 1;
    private static final Set<String> SUPPORTED_EVENT_TYPES = Set.of(
            AiEventTypes.AI_JOB_STARTED,
            AiEventTypes.AI_TOOL_STARTED,
            AiEventTypes.AI_TOOL_COMPLETED,
            AiEventTypes.AI_TOOL_FAILED,
            AiEventTypes.AI_JOB_COMPLETED,
            AiEventTypes.AI_JOB_FAILED
    );

    private final ObjectMapper objectMapper;

    public AiChatEventEnvelope parse(String kafkaKey, String rawValue) {
        if (rawValue == null || rawValue.isBlank()) {
            throw contract("event body must not be blank");
        }

        final JsonNode root;
        try {
            root = objectMapper.readTree(rawValue);
        } catch (Exception exception) {
            throw new AiEventContractException("event body is not valid JSON", exception);
        }

        if (root == null || !root.isObject()) {
            throw contract("event body must be a JSON object");
        }

        UUID eventId = uuid(root, "eventId");
        String eventType = text(root, "eventType");
        int eventVersion = integer(root, "eventVersion");
        if (eventVersion != SUPPORTED_EVENT_VERSION) {
            throw contract("unsupported eventVersion");
        }
        Instant occurredAt = instant(root, "occurredAt");
        String producer = text(root, "producer");
        if (!AiEventProducers.AI_AGENT.equals(producer)) {
            throw contract("unexpected event producer");
        }
        Long chatId = positiveLong(root, "chatId");
        Long aiJobId = positiveLong(root, "aiJobId");
        UUID executionId = uuid(root, "executionId");
        Long sequenceNo = positiveLong(root, "sequenceNo");
        if (sequenceNo > Integer.MAX_VALUE) {
            throw contract("sequenceNo exceeds database range");
        }
        JsonNode payload = required(root, "payload");
        if (!payload.isObject()) {
            throw contract("payload must be a JSON object");
        }

        if (!SUPPORTED_EVENT_TYPES.contains(eventType)) {
            throw contract("unsupported eventType");
        }
        if (!String.valueOf(chatId).equals(kafkaKey)) {
            throw contract("Kafka key does not match chatId");
        }

        validateEventPayload(eventType, payload);
        return new AiChatEventEnvelope(
                eventId,
                eventType,
                eventVersion,
                occurredAt,
                producer,
                chatId,
                aiJobId,
                executionId,
                sequenceNo,
                payload
        );
    }

    private void validateEventPayload(String eventType, JsonNode payload) {
        if (AiEventTypes.AI_JOB_COMPLETED.equals(eventType)) {
            String finalAnswer = text(payload, "finalAnswer");
            if (finalAnswer.isBlank()) {
                throw contract("finalAnswer must not be blank");
            }
            // Validate the optional approval at the Kafka boundary so malformed
            // records are acknowledged as permanent contract failures.
            parseApproval(payload);
            return;
        }
        if (AiEventTypes.AI_JOB_FAILED.equals(eventType)) {
            String terminalCode = text(payload, "terminalCode");
            if (terminalCode.isBlank() || terminalCode.length() > 64) {
                throw contract("terminalCode is invalid");
            }
            validatePublicMessage(payload);
            return;
        }
        if (AiEventTypes.AI_TOOL_STARTED.equals(eventType)
                || AiEventTypes.AI_TOOL_COMPLETED.equals(eventType)
                || AiEventTypes.AI_TOOL_FAILED.equals(eventType)) {
            uuid(payload, "toolCallId");
            String toolCode = text(payload, "toolCode");
            if (toolCode.isBlank() || toolCode.length() > 100) {
                throw contract("toolCode is invalid");
            }
            validatePublicMessage(payload);
            return;
        }
        validatePublicMessage(payload);
    }

    /**
     * Parses the optional approval carried by an AI job completion.
     *
     * The parser intentionally ignores additive fields that are not part of
     * {@link OrderApprovalCommand}; the producer may extend the event without
     * breaking the existing consumer contract.
     */
    public Optional<OrderApprovalCommand> parseApproval(JsonNode payload) {
        JsonNode approval = payload.get("approval");
        if (approval == null) {
            return Optional.empty();
        }
        if (approval.isNull() || !approval.isObject()) {
            throw contract("approval must be an object when present");
        }

        String approvalId = boundedText(approval, "approvalId", 64);
        String env = text(approval, "env");
        if (!Set.of("real", "demo").contains(env.trim().toLowerCase())) {
            throw contract("approval.env is invalid");
        }
        String symbol = boundedText(approval, "symbol", 20);
        String name = optionalText(approval, "name", 50);
        String side = text(approval, "side");
        if (!Set.of("buy", "sell").contains(side.trim().toLowerCase())) {
            throw contract("approval.side is invalid");
        }
        Integer qty = positiveInteger(approval, "qty");
        String orderType = text(approval, "orderType");
        if (!Set.of("limit", "market").contains(orderType.trim().toLowerCase())) {
            throw contract("approval.orderType is invalid");
        }
        Long price = optionalLong(approval, "price");
        Long estimatedAmount = requiredLong(approval, "estimatedAmount");
        Boolean isEstimate = optionalBoolean(approval, "isEstimate");
        Long referencePrice = optionalLong(approval, "referencePrice");
        Long worstCaseAmount = optionalLong(approval, "worstCaseAmount");
        Boolean isFullSell = optionalBoolean(approval, "isFullSell");
        Long profitLoss = optionalLong(approval, "profitLoss");
        BigDecimal profitLossRate = optionalDecimal(approval, "profitLossRate");
        List<String> warnings = optionalStringList(approval, "warnings");
        String expiresAt = text(approval, "expiresAt");
        try {
            OffsetDateTime.parse(expiresAt);
        } catch (DateTimeParseException exception) {
            throw new AiEventContractException("approval.expiresAt is invalid", exception);
        }

        return Optional.of(new OrderApprovalCommand(
                approvalId,
                env,
                symbol,
                name,
                side,
                qty,
                orderType,
                price,
                estimatedAmount,
                isEstimate,
                referencePrice,
                worstCaseAmount,
                isFullSell,
                profitLoss,
                profitLossRate,
                warnings,
                expiresAt
        ));
    }

    private void validatePublicMessage(JsonNode payload) {
        JsonNode node = payload.get("publicMessage");
        if (node != null && !node.isNull()) {
            if (!node.isTextual() || node.asText().length() > 500) {
                throw contract("publicMessage is invalid");
            }
        }
    }

    private static JsonNode required(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            throw contract(field + " is required");
        }
        return value;
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = required(node, field);
        if (!value.isTextual() || value.asText().isBlank()) {
            throw contract(field + " must be a non-blank string");
        }
        return value.asText();
    }

    private static String boundedText(JsonNode node, String field, int maxLength) {
        String value = text(node, field);
        if (value.length() > maxLength) {
            throw contract(field + " exceeds maximum length");
        }
        return value;
    }

    private static String optionalText(JsonNode node, String field, int maxLength) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isTextual() || value.asText().length() > maxLength) {
            throw contract(field + " must be a string");
        }
        return value.asText();
    }

    private static Integer positiveInteger(JsonNode node, String field) {
        JsonNode value = required(node, field);
        if (!value.isIntegralNumber() || value.asLong() < 1 || value.asLong() > Integer.MAX_VALUE) {
            throw contract(field + " must be a positive integer");
        }
        return value.asInt();
    }

    private static Long requiredLong(JsonNode node, String field) {
        JsonNode value = required(node, field);
        if (!value.isIntegralNumber()) {
            throw contract(field + " must be an integer");
        }
        return value.asLong();
    }

    private static Long optionalLong(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isIntegralNumber()) {
            throw contract(field + " must be an integer");
        }
        return value.asLong();
    }

    private static Boolean optionalBoolean(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isBoolean()) {
            throw contract(field + " must be a boolean");
        }
        return value.asBoolean();
    }

    private static BigDecimal optionalDecimal(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isNumber()) {
            throw contract(field + " must be a number");
        }
        try {
            return new BigDecimal(value.asText());
        } catch (NumberFormatException exception) {
            throw new AiEventContractException(field + " must be a number", exception);
        }
    }

    private static List<String> optionalStringList(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || value.isNull()) {
            return null;
        }
        if (!value.isArray()) {
            throw contract(field + " must be an array");
        }
        List<String> values = new ArrayList<>();
        for (JsonNode item : value) {
            if (!item.isTextual()) {
                throw contract(field + " must contain only strings");
            }
            values.add(item.asText());
        }
        return values;
    }

    private static int integer(JsonNode node, String field) {
        JsonNode value = required(node, field);
        if (!value.isIntegralNumber() || value.asLong() > Integer.MAX_VALUE
                || value.asLong() < Integer.MIN_VALUE) {
            throw contract(field + " must be an integer");
        }
        return value.asInt();
    }

    private static Long positiveLong(JsonNode node, String field) {
        JsonNode value = required(node, field);
        if (!value.isIntegralNumber() || value.asLong() <= 0) {
            throw contract(field + " must be positive");
        }
        return value.asLong();
    }

    private static UUID uuid(JsonNode node, String field) {
        String value = text(node, field);
        try {
            return UUID.fromString(value);
        } catch (IllegalArgumentException exception) {
            throw new AiEventContractException(field + " must be a UUID", exception);
        }
    }

    private static Instant instant(JsonNode node, String field) {
        String value = text(node, field);
        try {
            return Instant.parse(value);
        } catch (DateTimeParseException exception) {
            throw new AiEventContractException(field + " must be an ISO-8601 instant", exception);
        }
    }

    private static AiEventContractException contract(String message) {
        return new AiEventContractException(message);
    }
}
