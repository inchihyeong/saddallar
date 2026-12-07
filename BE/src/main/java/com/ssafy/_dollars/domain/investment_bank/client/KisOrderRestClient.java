package com.ssafy._dollars.domain.investment_bank.client;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.time.Duration;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;

/** Apache/KIS domestic-stock cash-order adapter. */
@Component
@Slf4j
public class KisOrderRestClient implements KisOrderClient {

    private static final String DEMO_BASE_URL = "https://openapivts.koreainvestment.com:29443";
    private static final String ORDER_PATH = "/uapi/domestic-stock/v1/trading/order-cash";
    private static final String REAL_BUY_TR_ID = "TTTC0012U";
    private static final String REAL_SELL_TR_ID = "TTTC0011U";
    private static final String DEMO_BUY_TR_ID = "VTTC0012U";
    private static final String DEMO_SELL_TR_ID = "VTTC0011U";
    private static final String KRX_EXCHANGE_ID = "KRX";
    // EGW00202 is a KIS gateway routing failure and cannot prove that no broker order was created.
    private static final List<String> AMBIGUOUS_CODES = List.of("EGW00201", "EGW00133", "EGW00123", "EGW00202");
    // APBK0013 is the only order-business rejection code already established by this adapter's tests.
    // New codes must be added only after their KIS semantics are verified.
    private static final List<String> DEFINITIVE_ORDER_REJECTION_CODES = List.of("APBK0013");
    private static final ObjectMapper DIAGNOSTIC_OBJECT_MAPPER = new ObjectMapper();

    private final Map<String, KisEnvironment> environments;
    private final ObjectMapper objectMapper;

    @Autowired
    public KisOrderRestClient(
            RestClient.Builder builder,
            ObjectMapper objectMapper,
            @Value("${ib.kis.base-url}") String realBaseUrl,
            @Value("${ib.kis.connect-timeout:3s}") Duration connectTimeout,
            @Value("${ib.kis.read-timeout:10s}") Duration readTimeout
    ) {
        this(builder, objectMapper, realBaseUrl, connectTimeout, readTimeout, true);
    }

    /** Package-private constructor for adapter tests using MockRestServiceServer. */
    KisOrderRestClient(RestClient.Builder builder, String realBaseUrl) {
        this(builder, new ObjectMapper(), realBaseUrl, null, null, false);
    }

    private KisOrderRestClient(
            RestClient.Builder builder,
            ObjectMapper objectMapper,
            String realBaseUrl,
            Duration connectTimeout,
            Duration readTimeout,
            boolean configureTimeouts
    ) {
        this.objectMapper = Objects.requireNonNull(objectMapper);
        this.environments = Map.of(
                "real", new KisEnvironment(
                        buildClient(builder, realBaseUrl, connectTimeout, readTimeout, configureTimeouts),
                        REAL_BUY_TR_ID, REAL_SELL_TR_ID),
                "demo", new KisEnvironment(
                        buildClient(builder, DEMO_BASE_URL, connectTimeout, readTimeout, configureTimeouts),
                        DEMO_BUY_TR_ID, DEMO_SELL_TR_ID)
        );
    }

    @Override
    public KisOrderResult placeOrder(KisOrderRequest request) {
        KisEnvironment environment = environments.get(request.tradingEnvironment());
        if (environment == null) {
            // Dispatch was already authorized by the caller; fail closed as ambiguous.
            return KisOrderResult.unknown("KIS_ORDER_INVALID_ENVIRONMENT");
        }

        String transactionId = request.side() == OrderSide.BUY
                ? environment.buyTransactionId()
                : environment.sellTransactionId();
        long startedAt = System.nanoTime();
        byte[] requestBody;
        try {
            requestBody = objectMapper.writeValueAsBytes(orderRequestBody(request));
        } catch (JsonProcessingException exception) {
            logDiagnostic(startedAt, null, KisDiagnosticMetadata.empty(), exception, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_REQUEST_SERIALIZATION_FAILED");
        }
        KisOrderResponse response;
        int httpStatus;
        try {
            ResponseEntity<KisOrderResponse> responseEntity = environment.client().post()
                    .uri(ORDER_PATH)
                    .contentType(MediaType.APPLICATION_JSON)
                    .contentLength(requestBody.length)
                    .header(HttpHeaders.AUTHORIZATION, "Bearer " + request.accessToken())
                    .header("appkey", request.appKey())
                    .header("appsecret", request.secretKey())
                    .header("tr_id", transactionId)
                    .header("custtype", "P")
                    .body(requestBody)
                    .retrieve()
                    .toEntity(KisOrderResponse.class);
            response = responseEntity.getBody();
            httpStatus = responseEntity.getStatusCode().value();
        } catch (HttpStatusCodeException exception) {
            String body = exception.getResponseBodyAsString();
            KisDiagnosticMetadata metadata = diagnosticMetadata(body);
            int status = exception.getStatusCode().value();
            if (containsAmbiguousCode(body) || exception.getStatusCode().value() == HttpStatus.REQUEST_TIMEOUT.value()
                    || status == 401
                    || status == 429
                    || exception instanceof HttpServerErrorException) {
                logDiagnostic(startedAt, status, metadata, exception, "UNKNOWN");
                logFailure(startedAt, "UNKNOWN");
                return KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS");
            }
            if (exception instanceof HttpClientErrorException) {
                String rejectionCode = status == HttpStatus.BAD_REQUEST.value()
                        ? definitiveBusinessRejectionCode(body)
                        : null;
                if (rejectionCode != null) {
                    logDiagnostic(startedAt, status, metadata, exception, "REJECTED");
                    logFailure(startedAt, "REJECTED");
                    return KisOrderResult.brokerRejected(rejectionCode);
                }
                logDiagnostic(startedAt, status, metadata, exception, "UNKNOWN");
                logFailure(startedAt, "UNKNOWN");
                return KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS");
            }
            logDiagnostic(startedAt, exception.getStatusCode().value(), metadata, exception, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS");
        } catch (RestClientException exception) {
            logDiagnostic(startedAt, null, KisDiagnosticMetadata.empty(), exception, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS");
        }

        if (response == null) {
            logDiagnostic(startedAt, httpStatus, KisDiagnosticMetadata.empty(), null, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_EMPTY_RESPONSE");
        }
        if (!"0".equals(response.returnCode())) {
            String rejectionCode = definitiveBusinessRejectionCode(response);
            if (rejectionCode != null) {
                logDiagnostic(startedAt, httpStatus, diagnosticMetadata(response), null, "REJECTED");
                logFailure(startedAt, "REJECTED");
                return KisOrderResult.brokerRejected(rejectionCode);
            }
            logDiagnostic(startedAt, httpStatus, diagnosticMetadata(response), null, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_AMBIGUOUS");
        }

        String externalOrderId = response.output() == null ? null : response.output().orderNumber();
        if (externalOrderId == null || externalOrderId.isBlank()) {
            logDiagnostic(startedAt, httpStatus, diagnosticMetadata(response), null, "UNKNOWN");
            logFailure(startedAt, "UNKNOWN");
            return KisOrderResult.unknown("KIS_ORDER_MISSING_ORDER_ID");
        }
        logDiagnostic(startedAt, httpStatus, diagnosticMetadata(response), null, "SUBMITTED");
        logSuccess(startedAt);
        return KisOrderResult.submitted(externalOrderId);
    }

    private static Map<String, String> orderRequestBody(KisOrderRequest request) {
        Map<String, String> body = new LinkedHashMap<>();
        body.put("CANO", request.accountNumber());
        body.put("ACNT_PRDT_CD", request.accountProductCode());
        body.put("PDNO", request.symbol());
        body.put("ORD_DVSN", orderDivision(request.orderType()));
        body.put("ORD_QTY", String.valueOf(request.quantity()));
        body.put("ORD_UNPR", orderUnitPrice(request));
        body.put("EXCG_ID_DVSN_CD", KRX_EXCHANGE_ID);
        body.put("SLL_TYPE", "");
        body.put("CNDT_PRIC", "");
        return body;
    }

    private static String orderDivision(OrderType orderType) {
        return orderType == OrderType.MARKET ? "01" : "00";
    }

    private static String orderUnitPrice(KisOrderRequest request) {
        return request.orderType() == OrderType.MARKET ? "0" : String.valueOf(request.price());
    }

    private static boolean containsAmbiguousCode(String value) {
        return value != null && AMBIGUOUS_CODES.stream().anyMatch(value::contains);
    }

    private static String definitiveBusinessRejectionCode(String responseBody) {
        if (responseBody == null || responseBody.isBlank()) {
            return null;
        }
        try {
            return definitiveBusinessRejectionCode(
                    DIAGNOSTIC_OBJECT_MAPPER.readValue(responseBody, KisOrderResponse.class));
        } catch (Exception ignored) {
            return null;
        }
    }

    private static String definitiveBusinessRejectionCode(KisOrderResponse response) {
        if (response == null || !"1".equals(response.returnCode())) {
            return null;
        }
        String messageCode = safeDiagnosticCode(response.messageCode());
        if (messageCode == null
                || containsAmbiguousCode(messageCode)
                || !DEFINITIVE_ORDER_REJECTION_CODES.contains(messageCode)) {
            return null;
        }
        return messageCode;
    }

    private void logDiagnostic(
            long startedAt,
            Integer httpStatus,
            KisDiagnosticMetadata metadata,
            Throwable exception,
            String result
    ) {
        log.atDebug()
                .addKeyValue("event", "external_api_debug")
                .addKeyValue("target", "KIS")
                .addKeyValue("operation", "ORDER_CASH")
                .addKeyValue("httpStatus", httpStatus)
                .addKeyValue("rtCd", metadata.returnCode())
                .addKeyValue("msgCd", metadata.messageCode())
                .addKeyValue("exceptionType", exception == null ? null : exception.getClass().getSimpleName())
                .addKeyValue("result", result)
                .addKeyValue("elapsedMs", elapsedMs(startedAt))
                .log("KIS order request diagnostic");
    }

    private static KisDiagnosticMetadata diagnosticMetadata(KisOrderResponse response) {
        return new KisDiagnosticMetadata(
                safeDiagnosticCode(response.returnCode()),
                safeDiagnosticCode(response.messageCode())
        );
    }

    private static KisDiagnosticMetadata diagnosticMetadata(String responseBody) {
        if (responseBody == null || responseBody.isBlank()) {
            return KisDiagnosticMetadata.empty();
        }
        try {
            JsonNode root = DIAGNOSTIC_OBJECT_MAPPER.readTree(responseBody);
            return new KisDiagnosticMetadata(
                    safeDiagnosticCode(root.path("rt_cd").asText(null)),
                    safeDiagnosticCode(root.path("msg_cd").asText(null))
            );
        } catch (Exception ignored) {
            return KisDiagnosticMetadata.empty();
        }
    }

    private static String safeDiagnosticCode(String value) {
        return value != null && value.matches("[A-Za-z0-9_-]{1,64}") ? value : null;
    }

    private void logSuccess(long startedAt) {
        log.atInfo()
                .addKeyValue("event", "external_api_completed")
                .addKeyValue("target", "KIS")
                .addKeyValue("operation", "ORDER_CASH")
                .addKeyValue("result", "SUBMITTED")
                .addKeyValue("elapsedMs", elapsedMs(startedAt))
                .log("KIS order request submitted");
    }

    private void logFailure(long startedAt, String result) {
        log.atWarn()
                .addKeyValue("event", "external_api_failed")
                .addKeyValue("target", "KIS")
                .addKeyValue("operation", "ORDER_CASH")
                .addKeyValue("result", result)
                .addKeyValue("elapsedMs", elapsedMs(startedAt))
                .log("KIS order request completed without submission");
    }

    private static long elapsedMs(long startedAt) {
        return Duration.ofNanos(System.nanoTime() - startedAt).toMillis();
    }

    private static RestClient buildClient(
            RestClient.Builder builder,
            String baseUrl,
            Duration connectTimeout,
            Duration readTimeout,
            boolean configureTimeouts
    ) {
        RestClient.Builder configured = builder.clone().baseUrl(baseUrl);
        if (configureTimeouts) {
            SimpleClientHttpRequestFactory factory = new SimpleClientHttpRequestFactory();
            factory.setConnectTimeout(connectTimeout);
            factory.setReadTimeout(readTimeout);
            configured.requestFactory(factory);
        }
        return configured.build();
    }

    private record KisEnvironment(RestClient client, String buyTransactionId, String sellTransactionId) {
    }

    private record KisDiagnosticMetadata(String returnCode, String messageCode) {

        private static KisDiagnosticMetadata empty() {
            return new KisDiagnosticMetadata(null, null);
        }
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record KisOrderResponse(
            @JsonProperty("rt_cd") String returnCode,
            @JsonProperty("msg_cd") String messageCode,
            @JsonProperty("msg1") String message,
            @JsonProperty("output") Output output
    ) {
        @JsonIgnoreProperties(ignoreUnknown = true)
        record Output(
                @JsonProperty("ODNO") String orderNumber,
                @JsonProperty("KRX_FWDG_ORD_ORGNO") String orderOrganizationNumber
        ) {
        }
    }
}
