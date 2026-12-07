package com.ssafy._dollars.domain.chat.ai.event;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import java.util.UUID;

import org.junit.jupiter.api.Test;

import tools.jackson.databind.ObjectMapper;

class AiChatEventParserTest {

    private static final UUID EVENT_ID = UUID.fromString("11111111-1111-1111-1111-111111111111");
    private static final UUID EXECUTION_ID = UUID.fromString("22222222-2222-2222-2222-222222222222");
    private static final UUID TOOL_CALL_ID = UUID.fromString("33333333-3333-3333-3333-333333333333");

    private final AiChatEventParser parser = new AiChatEventParser(new ObjectMapper());

    @Test
    void parsesStartedEvent() {
        AiChatEventEnvelope event = parser.parse("100", envelope("AI_JOB_STARTED", "{}"));

        assertThat(event.eventId()).isEqualTo(EVENT_ID);
        assertThat(event.chatId()).isEqualTo(100L);
        assertThat(event.executionId()).isEqualTo(EXECUTION_ID);
        assertThat(event.sequenceNo()).isEqualTo(1L);
    }

    @Test
    void parsesToolEvent() {
        AiChatEventEnvelope event = parser.parse("100", envelope(
                "AI_TOOL_STARTED",
                "{\"toolCallId\":\"" + TOOL_CALL_ID + "\",\"toolCode\":\"KIS_STOCK_PRICE\",\"publicMessage\":\"조회 중\"}"
        ));

        assertThat(event.eventType()).isEqualTo("AI_TOOL_STARTED");
        assertThat(event.payload().get("toolCode").asText()).isEqualTo("KIS_STOCK_PRICE");
    }

    @Test
    void parsesCompletedAndFailedEvents() {
        assertThat(parser.parse("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"완료\"}")).eventType())
                .isEqualTo("AI_JOB_COMPLETED");
        assertThat(parser.parse("100", envelope("AI_JOB_FAILED", "{\"terminalCode\":\"AI_PROVIDER_UNAVAILABLE\"}")).eventType())
                .isEqualTo("AI_JOB_FAILED");
    }

    @Test
    void parsesOptionalApprovalAndIgnoresAdditiveFields() {
        AiChatEventEnvelope event = parser.parse("100", envelope("AI_JOB_COMPLETED", approvalPayload()));

        assertThat(parser.parseApproval(event.payload())).isPresent()
                .get()
                .extracting(command -> command.approvalId())
                .isEqualTo("approval-001");
    }

    @Test
    void completionWithoutApprovalRemainsValid() {
        AiChatEventEnvelope event = parser.parse("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"일반 답변\"}"));

        assertThat(parser.parseApproval(event.payload())).isEmpty();
    }

    @Test
    void rejectsNullNonObjectAndMalformedApproval() {
        assertContractFailure("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"답변\",\"approval\":null}"));
        assertContractFailure("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"답변\",\"approval\":\"invalid\"}"));
        assertContractFailure("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"답변\",\"approval\":{" +
                "\"env\":\"real\"}}"));
        assertContractFailure("100", envelope("AI_JOB_COMPLETED", "{\"finalAnswer\":\"답변\",\"approval\":{" +
                "\"approvalId\":\"a\",\"env\":\"real\",\"symbol\":\"012800\",\"side\":\"BUY\"," +
                "\"qty\":\"one\",\"orderType\":\"LIMIT\",\"estimatedAmount\":1," +
                "\"expiresAt\":\"2026-09-20T11:33:00+09:00\"}}"));
    }

    @Test
    void rejectsMalformedAndInvalidEnvelope() {
        assertContractFailure("100", "not-json");
        assertContractFailure("100", envelopeWithout("eventId"));
        assertContractFailure("100", envelopeWith("eventVersion", "2"));
        assertContractFailure("100", envelope("UNKNOWN", "{}"));
        assertContractFailure("100", envelopeWith("producer", "\"backend\""));
        assertContractFailure("999", envelope("AI_JOB_STARTED", "{}"));
        assertContractFailure("100", envelopeWithout("executionId"));
        assertContractFailure("100", envelopeWith("sequenceNo", "0"));
        assertContractFailure("100", envelope("AI_JOB_COMPLETED", "{}"));
        assertContractFailure("100", envelope("AI_JOB_FAILED", "{\"terminalCode\":\" \"}"));
        assertContractFailure("100", envelope("AI_TOOL_STARTED", "{\"toolCallId\":\"bad\",\"toolCode\":\"KIS\"}"));
    }

    private void assertContractFailure(String key, String value) {
        assertThatThrownBy(() -> parser.parse(key, value))
                .isInstanceOf(AiEventContractException.class);
    }

    private static String envelope(String eventType, String payload) {
        return "{" +
                "\"eventId\":\"" + EVENT_ID + "\"," +
                "\"eventType\":\"" + eventType + "\"," +
                "\"eventVersion\":1," +
                "\"occurredAt\":\"2026-09-18T07:00:00Z\"," +
                "\"producer\":\"ai-agent\"," +
                "\"chatId\":100," +
                "\"aiJobId\":500," +
                "\"executionId\":\"" + EXECUTION_ID + "\"," +
                "\"sequenceNo\":1," +
                "\"payload\":" + payload +
                "}";
    }

    private static String envelopeWithout(String field) {
        String value = envelope("AI_JOB_STARTED", "{}");
        return value.replace("\"" + field + "\":\"" + (field.equals("eventId") ? EVENT_ID : EXECUTION_ID) + "\",", "")
                .replace("\"" + field + "\":1,", "");
    }

    private static String envelopeWith(String field, String replacement) {
        String value = envelope("AI_JOB_STARTED", "{}");
        if ("producer".equals(field)) {
            return value.replace("\"producer\":\"ai-agent\"", "\"producer\":" + replacement);
        }
        if ("eventVersion".equals(field)) {
            return value.replace("\"eventVersion\":1", "\"eventVersion\":" + replacement);
        }
        return value.replace("\"sequenceNo\":1", "\"sequenceNo\":" + replacement);
    }

    private static String approvalPayload() {
        return "{\"finalAnswer\":\"승인 요청\",\"approval\":{" +
                "\"approvalId\":\"approval-001\",\"env\":\"real\",\"symbol\":\"012800\"," +
                "\"name\":\"대창\",\"side\":\"BUY\",\"qty\":1,\"orderType\":\"LIMIT\"," +
                "\"price\":1187,\"estimatedAmount\":1187,\"isEstimate\":false," +
                "\"expiresAt\":\"2026-09-20T11:33:00+09:00\",\"warnings\":[]," +
                "\"futureField\":\"ignored\"}}";
    }
}
