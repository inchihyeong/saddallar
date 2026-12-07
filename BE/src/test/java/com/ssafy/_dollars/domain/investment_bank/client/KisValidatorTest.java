package com.ssafy._dollars.domain.investment_bank.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withBadRequest;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServiceUnavailable;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.LoggerContext;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.boot.logging.logback.StructuredLogEncoder;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.client.ResponseActions;
import org.springframework.web.client.RestClient;

class KisValidatorTest {

    private static final ObjectMapper OBJECT_MAPPER = new ObjectMapper();
    private static final String REAL_BASE_URL = "https://kis.example";
    private static final String DEMO_BASE_URL = "https://openapivts.koreainvestment.com:29443";
    private static final String APP_KEY = "test-app-key";
    private static final String SECRET_KEY = "test-app-secret";
    private static final String ACCOUNT_NUMBER = "01234567";
    private static final String ACCOUNT_PRODUCT_CODE = "01";
    private static final String ACCESS_TOKEN = "test-kis-access-token";
    private static final String BALANCE_PATH = "/uapi/domestic-stock/v1/trading/inquire-balance";

    private final Logger logger = (Logger) LoggerFactory.getLogger(KisValidator.class);
    private ListAppender<ILoggingEvent> appender;
    private MockRestServiceServer server;
    private KisValidator validator;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        validator = new KisValidator(builder, REAL_BASE_URL);

        appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
    }

    @AfterEach
    void tearDown() {
        server.verify();
        logger.detachAppender(appender);
        appender.stop();
    }

    @Test
    void validatesTokenAndAccountAndReturnsTheSameIssuedToken() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withSuccess(emptyBalanceResponse(), MediaType.APPLICATION_JSON));

        IbToken token = validator.validate(
                APP_KEY,
                SECRET_KEY,
                ACCOUNT_NUMBER,
                ACCOUNT_PRODUCT_CODE,
                "real"
        );

        assertThat(token.accessToken()).isEqualTo(ACCESS_TOKEN);
        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(0, Level.INFO, "external_api_completed", "ISSUE_TOKEN", "success", null);
        assertIntegrationLog(1, Level.INFO, "external_api_completed", "VERIFY_ACCOUNT", "success", null);
        assertLogstashJson(eventAt(1), "external_api_completed", "VERIFY_ACCOUNT", "success", null);
        assertNoSensitiveValues();
    }

    @Test
    void issueTokenOnlyCallsTokenEndpoint() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));

        IbToken token = validator.issueToken(APP_KEY, SECRET_KEY, "real");

        assertThat(token.accessToken()).isEqualTo(ACCESS_TOKEN);
        assertThat(appender.list).hasSize(1);
        assertIntegrationLog(0, Level.INFO, "external_api_completed", "ISSUE_TOKEN", "success", null);
    }

    @Test
    void emptyBalanceIsStillAValidAccountAndDemoUsesDemoMapping() {
        expectTokenRequest(DEMO_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(DEMO_BASE_URL, "VTTC8434R")
                .andRespond(withSuccess(emptyBalanceResponse(), MediaType.APPLICATION_JSON));

        IbToken token = validator.validate(
                APP_KEY,
                SECRET_KEY,
                ACCOUNT_NUMBER,
                ACCOUNT_PRODUCT_CODE,
                "demo"
        );

        assertThat(token.accessToken()).isEqualTo(ACCESS_TOKEN);
        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(1, Level.INFO, "external_api_completed", "VERIFY_ACCOUNT", "success", null);
    }

    @Test
    void logsInvalidCredentialsAndSkipsAccountVerificationWhenTokenIssueFails() {
        expectTokenRequest(REAL_BASE_URL).andRespond(withBadRequest().body("invalid credentials"));

        assertBusinessException(ErrorCode.INVALID_IB_CREDENTIALS);

        assertThat(appender.list).hasSize(1);
        assertIntegrationLog(0, Level.WARN, "external_api_failed", "ISSUE_TOKEN", "failed", "INVALID_CREDENTIALS");
    }

    @Test
    void logsTokenRateLimitAndSkipsAccountVerification() {
        expectTokenRequest(REAL_BASE_URL).andRespond(withBadRequest().body("EGW00133"));

        assertBusinessException(ErrorCode.IB_RATE_LIMITED);

        assertThat(appender.list).hasSize(1);
        assertIntegrationLog(0, Level.WARN, "external_api_failed", "ISSUE_TOKEN", "failed", "RATE_LIMITED");
    }

    @Test
    void logsTokenUnavailableAndSkipsAccountVerification() {
        expectTokenRequest(REAL_BASE_URL).andRespond(withServiceUnavailable());

        assertBusinessException(ErrorCode.IB_UNAVAILABLE);

        assertThat(appender.list).hasSize(1);
        assertIntegrationLog(0, Level.WARN, "external_api_failed", "ISSUE_TOKEN", "failed", "UNAVAILABLE");
    }

    @Test
    void mapsBusinessAccountFailureToInvalidIbAccount() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withSuccess(accountFailureResponse(), MediaType.APPLICATION_JSON));

        assertBusinessException(ErrorCode.INVALID_IB_ACCOUNT);

        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(0, Level.INFO, "external_api_completed", "ISSUE_TOKEN", "success", null);
        assertIntegrationLog(1, Level.WARN, "external_api_failed", "VERIFY_ACCOUNT", "failed", "INVALID_ACCOUNT");
    }

    @Test
    void mapsAccountRateLimitToIbRateLimited() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withStatus(HttpStatus.TOO_MANY_REQUESTS));

        assertBusinessException(ErrorCode.IB_RATE_LIMITED);

        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(1, Level.WARN, "external_api_failed", "VERIFY_ACCOUNT", "failed", "RATE_LIMITED");
    }

    @Test
    void rateLimitOn500IsRateLimitedNotUnavailable() {
        // 💰 KIS 는 초당 제한을 429 가 아니라 500 + EGW00201 로 보낸다 (MCP 실측 2026-09-04).
        // 상태 코드로 먼저 갈라 UNAVAILABLE 로 보내면 프론트가 재시도 안내를 못 한다.
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR)
                        .contentType(MediaType.APPLICATION_JSON)
                        .body(rateLimitResponse()));

        assertBusinessException(ErrorCode.IB_RATE_LIMITED);

        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(1, Level.WARN, "external_api_failed", "VERIFY_ACCOUNT", "failed", "RATE_LIMITED");
    }

    @Test
    void tokenRateLimitOn500IsRateLimitedNotUnavailable() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR)
                        .contentType(MediaType.APPLICATION_JSON)
                        .body(rateLimitResponse()));

        assertBusinessException(ErrorCode.IB_RATE_LIMITED);

        assertThat(appender.list).hasSize(1);
        assertIntegrationLog(0, Level.WARN, "external_api_failed", "ISSUE_TOKEN", "failed", "RATE_LIMITED");
    }

    @Test
    void rateLimitInside200BodyIsRateLimitedNotInvalidAccount() {
        // rt_cd 는 HTTP 200 안에서도 갈린다. 여기서 레이트리밋을 INVALID_ACCOUNT 로 보내면
        // 사용자가 "계좌번호가 틀렸다"고 오해해 정상 계좌를 다시 입력한다.
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withSuccess(rateLimitResponse(), MediaType.APPLICATION_JSON));

        assertBusinessException(ErrorCode.IB_RATE_LIMITED);

        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(1, Level.WARN, "external_api_failed", "VERIFY_ACCOUNT", "failed", "RATE_LIMITED");
    }

    @Test
    void mapsAccountUnavailableToIbUnavailable() {
        expectTokenRequest(REAL_BASE_URL)
                .andRespond(withSuccess(successResponse(), MediaType.APPLICATION_JSON));
        expectBalanceRequest(REAL_BASE_URL, "TTTC8434R")
                .andRespond(withServiceUnavailable());

        assertBusinessException(ErrorCode.IB_UNAVAILABLE);

        assertThat(appender.list).hasSize(2);
        assertIntegrationLog(1, Level.WARN, "external_api_failed", "VERIFY_ACCOUNT", "failed", "UNAVAILABLE");
    }

    @Test
    void rejectsInvalidEnvironmentBeforeAnyHttpCall() {
        assertThatThrownBy(() -> validator.validate(
                APP_KEY,
                SECRET_KEY,
                ACCOUNT_NUMBER,
                ACCOUNT_PRODUCT_CODE,
                "prod"
        ))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INVALID_IB_ACCOUNT)
                );

        assertThat(appender.list).isEmpty();
    }

    @Test
    void rejectsInvalidAccountInputBeforeTokenIssue() {
        assertThatThrownBy(() -> validator.validate(
                APP_KEY,
                SECRET_KEY,
                "123",
                ACCOUNT_PRODUCT_CODE,
                "real"
        ))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.INVALID_IB_ACCOUNT)
                );

        assertThat(appender.list).isEmpty();
    }

    private ResponseActions expectTokenRequest(String baseUrl) {
        return server.expect(requestTo(baseUrl + "/oauth2/tokenP"))
                .andExpect(method(HttpMethod.POST));
    }

    private ResponseActions expectBalanceRequest(String baseUrl, String trId) {
        return server.expect(requestTo(balanceRequestUrl(baseUrl)))
                .andExpect(method(HttpMethod.GET))
                .andExpect(header(HttpHeaders.AUTHORIZATION, "Bearer " + ACCESS_TOKEN))
                .andExpect(header("appkey", APP_KEY))
                .andExpect(header("appsecret", SECRET_KEY))
                .andExpect(header("tr_id", trId))
                .andExpect(header("custtype", "P"));
    }

    private String balanceRequestUrl(String baseUrl) {
        return baseUrl + BALANCE_PATH
                + "?CANO=" + ACCOUNT_NUMBER
                + "&ACNT_PRDT_CD=" + ACCOUNT_PRODUCT_CODE
                + "&AFHR_FLPR_YN=N"
                + "&OFL_YN="
                + "&INQR_DVSN=02"
                + "&UNPR_DVSN=01"
                + "&FUND_STTL_ICLD_YN=N"
                + "&FNCG_AMT_AUTO_RDPT_YN=N"
                + "&PRCS_DVSN=00"
                + "&CTX_AREA_FK100="
                + "&CTX_AREA_NK100=";
    }

    private void assertBusinessException(ErrorCode expectedErrorCode) {
        assertThatThrownBy(() -> validator.validate(
                APP_KEY,
                SECRET_KEY,
                ACCOUNT_NUMBER,
                ACCOUNT_PRODUCT_CODE,
                "real"
        ))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(expectedErrorCode)
                );
    }

    private void assertIntegrationLog(
            int index,
            Level level,
            String eventName,
            String operation,
            String result,
            String reason
    ) {
        ILoggingEvent event = eventAt(index);
        Map<String, String> values = keyValues(event);

        assertThat(event.getLevel()).isEqualTo(level);
        assertThat(values)
                .containsEntry("event", eventName)
                .containsEntry("target", "KIS")
                .containsEntry("operation", operation)
                .containsEntry("result", result);
        assertThat(Long.parseLong(values.get("elapsedMs"))).isGreaterThanOrEqualTo(0);
        if (reason == null) {
            assertThat(values).doesNotContainKey("reason");
        } else {
            assertThat(values).containsEntry("reason", reason);
        }
        assertThat(event.getThrowableProxy()).isNull();
    }

    private ILoggingEvent eventAt(int index) {
        assertThat(appender.list).hasSizeGreaterThan(index);
        return appender.list.get(index);
    }

    private Map<String, String> keyValues(ILoggingEvent event) {
        return event.getKeyValuePairs().stream()
                .collect(Collectors.toMap(
                        pair -> pair.key,
                        pair -> String.valueOf(pair.value)
                ));
    }

    private void assertNoSensitiveValues() {
        appender.list.forEach(event -> {
            String rendered = event.getFormattedMessage() + event.getKeyValuePairs();
            assertThat(rendered).doesNotContain(APP_KEY, SECRET_KEY, ACCOUNT_NUMBER, ACCESS_TOKEN);
        });
    }

    private void assertLogstashJson(
            ILoggingEvent event,
            String eventName,
            String operation,
            String result,
            String reason
    ) {
        String json = formatAsLogstashJson(event);
        JsonNode fields;
        try {
            fields = OBJECT_MAPPER.readTree(json);
        } catch (Exception exception) {
            throw new AssertionError("Spring Boot Logstash formatter did not emit valid JSON", exception);
        }

        assertThat(fields.path("event").asText()).isEqualTo(eventName);
        assertThat(fields.path("target").asText()).isEqualTo("KIS");
        assertThat(fields.path("operation").asText()).isEqualTo(operation);
        assertThat(fields.path("result").asText()).isEqualTo(result);
        assertThat(fields.path("elapsedMs").asLong()).isGreaterThanOrEqualTo(0);
        if (reason == null) {
            assertThat(fields.has("reason")).isFalse();
        } else {
            assertThat(fields.path("reason").asText()).isEqualTo(reason);
        }
        assertThat(json).doesNotContain(APP_KEY, SECRET_KEY, ACCOUNT_NUMBER, ACCESS_TOKEN);
    }

    private String formatAsLogstashJson(ILoggingEvent event) {
        LoggerContext context = new LoggerContext();
        context.putObject(Environment.class.getName(), new MockEnvironment());

        StructuredLogEncoder encoder = new StructuredLogEncoder();
        encoder.setContext(context);
        encoder.setFormat("logstash");
        encoder.start();
        try {
            return new String(encoder.encode(event), StandardCharsets.UTF_8);
        } finally {
            encoder.stop();
            context.stop();
        }
    }

    private String successResponse() {
        return """
                {
                  "access_token": "%s",
                  "token_type": "Bearer",
                  "expires_in": 86400,
                  "access_token_token_expired": "2026-09-11 12:00:00"
                }
                """.formatted(ACCESS_TOKEN);
    }

    private String emptyBalanceResponse() {
        return """
                {
                  "rt_cd": "0",
                  "msg_cd": "MCA00000",
                  "msg1": "정상 처리되었습니다.",
                  "output1": []
                }
                """;
    }

    private String rateLimitResponse() {
        return """
                {
                  "rt_cd": "1",
                  "msg_cd": "EGW00201",
                  "msg1": "초당 거래건수를 초과하였습니다."
                }
                """;
    }

    private String accountFailureResponse() {
        return """
                {
                  "rt_cd": "1",
                  "msg_cd": "OPSP0001",
                  "msg1": "account verification failed"
                }
                """;
    }
}
