package com.ssafy._dollars.domain.investment_bank.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.reconciliation.BrokerCancellationState;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import java.io.IOException;
import java.math.BigDecimal;
import java.time.Clock;
import java.time.Duration;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/** Read-only KIS domestic-stock daily order/fill inquiry. No retry and no persistence. */
@Component
public class KisOrderInquiryRestClient {

    private static final String DEMO_BASE_URL = "https://openapivts.koreainvestment.com:29443";
    private static final String PATH = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld";
    private static final String RATE_LIMIT_CODE = "EGW00201";
    private static final String TOKEN_EXPIRED_CODE = "EGW00123";
    private static final DateTimeFormatter KIS_DATE = DateTimeFormatter.BASIC_ISO_DATE;
    private static final Set<String> CONTINUATION_FLAGS = Set.of("M", "F");

    private final Map<String, RestClient> clients;
    private final ObjectMapper objectMapper;
    private final Clock clock;
    private final int maxPages;

    @Autowired
    public KisOrderInquiryRestClient(
            RestClient.Builder builder,
            ObjectMapper objectMapper,
            Clock clock,
            @Value("${ib.kis.base-url}") String realBaseUrl,
            @Value("${ib.kis.connect-timeout:3s}") Duration connectTimeout,
            @Value("${ib.kis.read-timeout:10s}") Duration readTimeout,
            @Value("${ib.kis.order-inquiry.max-pages:10}") int maxPages
    ) {
        this(builder, objectMapper, clock, realBaseUrl, connectTimeout, readTimeout, maxPages, true);
    }

    /** Package-private constructor for MockRestServiceServer tests. */
    KisOrderInquiryRestClient(RestClient.Builder builder, String realBaseUrl, Clock clock, int maxPages) {
        this(builder, new ObjectMapper(), clock, realBaseUrl, null, null, maxPages, false);
    }

    private KisOrderInquiryRestClient(
            RestClient.Builder builder,
            ObjectMapper objectMapper,
            Clock clock,
            String realBaseUrl,
            Duration connectTimeout,
            Duration readTimeout,
            int maxPages,
            boolean configureTimeouts
    ) {
        if (maxPages < 1) {
            throw new IllegalArgumentException("maxPages must be positive");
        }
        this.objectMapper = Objects.requireNonNull(objectMapper);
        this.clock = Objects.requireNonNull(clock);
        this.maxPages = maxPages;
        clients = Map.of(
                "real", buildClient(builder, realBaseUrl, connectTimeout, readTimeout, configureTimeouts),
                "demo", buildClient(builder, DEMO_BASE_URL, connectTimeout, readTimeout, configureTimeouts)
        );
    }

    /** Credentials are supplied transiently by the account/crypto/token layer and never retained. */
    public BrokerOrderInquiryResult inquire(
            ReconciliationContext context,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode
    ) {
        if (context.externalOrderId() == null || context.externalOrderId().isBlank()) {
            return new BrokerOrderInquiryResult.MissingExternalOrderId(context.orderId());
        }
        if (context.queryTradeDate() == null) {
            return new BrokerOrderInquiryResult.Unsupported("MISSING_QUERY_TRADE_DATE", 0);
        }
        if (!"KIS".equals(context.brokerCode())) {
            return new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_BROKER", 0);
        }
        RestClient client = clients.get(context.environment());
        if (client == null) {
            return new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_ENVIRONMENT", 0);
        }
        if (accessToken == null || appKey == null || secretKey == null || accountNumber == null
                || accountProductCode == null) {
            return new BrokerOrderInquiryResult.LocalFailure("CREDENTIALS_UNAVAILABLE");
        }

        LocalDate todayKorea = LocalDate.now(clock.withZone(ReconciliationContext.KOREA_ZONE));
        if (context.queryTradeDate().isAfter(todayKorea)) {
            return new BrokerOrderInquiryResult.Unsupported("QUERY_DATE_IN_FUTURE", 0);
        }
        boolean olderThanThreeMonths = context.queryTradeDate().isBefore(todayKorea.minusMonths(3));
        String trId = transactionId(context.environment(), olderThanThreeMonths);

        List<BrokerOrderSnapshot> candidates = new ArrayList<>();
        Set<String> visitedContinuationKeys = new HashSet<>();
        String fk = "";
        String nk = "";
        String requestContinuation = "";

        for (int page = 1; page <= maxPages; page++) {
            HttpReply reply;
            try {
                reply = requestPage(client, context, accessToken, appKey, secretKey,
                        accountNumber, accountProductCode, trId, fk, nk, requestContinuation);
            } catch (RestClientException exception) {
                return new BrokerOrderInquiryResult.TransportFailure(exception.getClass().getSimpleName(), null, page - 1);
            }

            PageEnvelope envelope = parseEnvelope(reply.body(), page);
            if (reply.status() < 200 || reply.status() >= 300) {
                if (RATE_LIMIT_CODE.equals(envelope.messageCode()) || reply.status() == 429) {
                    return new BrokerOrderInquiryResult.RateLimited(envelope.messageCode(), reply.status(), page);
                }
                if (reply.status() == 401 || TOKEN_EXPIRED_CODE.equals(envelope.messageCode())) {
                    return new BrokerOrderInquiryResult.Unauthorized(reply.status(), page);
                }
                if (reply.status() >= 500) {
                    return new BrokerOrderInquiryResult.TransportFailure("HTTP_" + reply.status(), reply.status(), page);
                }
                return new BrokerOrderInquiryResult.HttpFailure(reply.status(), page);
            }
            if (envelope.parseFailure() != null) {
                return envelope.parseFailure();
            }
            if (!"0".equals(envelope.returnCode())) {
                if (RATE_LIMIT_CODE.equals(envelope.messageCode())) {
                    return new BrokerOrderInquiryResult.RateLimited(envelope.messageCode(), reply.status(), page);
                }
                if (TOKEN_EXPIRED_CODE.equals(envelope.messageCode())) {
                    return new BrokerOrderInquiryResult.Unauthorized(reply.status(), page);
                }
                return new BrokerOrderInquiryResult.BrokerError(
                        envelope.returnCode(), envelope.messageCode(), page);
            }

            for (JsonNode row : envelope.rows()) {
                if (!row.isObject()) {
                    return new BrokerOrderInquiryResult.InvalidResponse("INVALID_ROW", "output1", page);
                }
                String rowOrderId = optionalString(row, "odno");
                if (rowOrderId == null || !context.externalOrderId().equals(rowOrderId)) {
                    continue;
                }
                try {
                    candidates.add(toSnapshot(context, row, page));
                } catch (PayloadFailure failure) {
                    if (failure.unsupported()) {
                        return new BrokerOrderInquiryResult.Unsupported(failure.code(), page);
                    }
                    return new BrokerOrderInquiryResult.InvalidResponse(failure.code(), failure.field(), page);
                }
            }

            if (!CONTINUATION_FLAGS.contains(reply.continuationFlag())) {
                if (candidates.isEmpty()) {
                    return new BrokerOrderInquiryResult.NotFound(context.queryTradeDate(), page);
                }
                return selectSnapshot(candidates, page);
            }
            if (page == maxPages) {
                return new BrokerOrderInquiryResult.Unsupported("PAGINATION_PAGE_LIMIT_EXCEEDED", page);
            }
            if (envelope.nextFk().isBlank() && envelope.nextNk().isBlank()) {
                return new BrokerOrderInquiryResult.Unsupported("PAGINATION_CONTINUATION_KEY_MISSING", page);
            }
            String continuationKey = envelope.nextFk() + "\u0000" + envelope.nextNk();
            if (!visitedContinuationKeys.add(continuationKey)) {
                return new BrokerOrderInquiryResult.Unsupported("PAGINATION_CONTINUATION_KEY_REPEATED", page);
            }
            fk = envelope.nextFk();
            nk = envelope.nextNk();
            requestContinuation = "N";
        }
        return new BrokerOrderInquiryResult.Unsupported("PAGINATION_PAGE_LIMIT_EXCEEDED", maxPages);
    }

    private HttpReply requestPage(
            RestClient client,
            ReconciliationContext context,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode,
            String trId,
            String fk,
            String nk,
            String requestContinuation
    ) {
        return client.get()
                .uri(uriBuilder -> uriBuilder.path(PATH)
                        .queryParam("CANO", accountNumber)
                        .queryParam("ACNT_PRDT_CD", accountProductCode)
                        .queryParam("INQR_STRT_DT", KIS_DATE.format(context.queryTradeDate()))
                        .queryParam("INQR_END_DT", KIS_DATE.format(context.queryTradeDate()))
                        .queryParam("SLL_BUY_DVSN_CD", "00")
                        .queryParam("PDNO", context.symbol())
                        .queryParam("CCLD_DVSN", "00")
                        .queryParam("INQR_DVSN", "00")
                        .queryParam("INQR_DVSN_3", "00")
                        .queryParam("ORD_GNO_BRNO", "")
                        .queryParam("ODNO", context.externalOrderId())
                        .queryParam("INQR_DVSN_1", "")
                        .queryParam("EXCG_ID_DVSN_CD", "KRX")
                        .queryParam("CTX_AREA_FK100", fk)
                        .queryParam("CTX_AREA_NK100", nk)
                        .build())
                .header(HttpHeaders.AUTHORIZATION, "Bearer " + accessToken)
                .header("appkey", appKey)
                .header("appsecret", secretKey)
                .header("tr_id", trId)
                .header("custtype", "P")
                .headers(headers -> {
                    if (!requestContinuation.isBlank()) {
                        headers.set("tr_cont", requestContinuation);
                    }
                })
                .exchange((request, response) -> new HttpReply(
                        response.getStatusCode().value(),
                        response.getHeaders().getFirst("tr_cont"),
                        new String(response.getBody().readAllBytes(), java.nio.charset.StandardCharsets.UTF_8)
                ));
    }

    private PageEnvelope parseEnvelope(String body, int page) {
        try {
            JsonNode root = objectMapper.readTree(body);
            if (root == null || !root.isObject()) {
                return PageEnvelope.failure(new BrokerOrderInquiryResult.InvalidResponse("INVALID_ENVELOPE", "root", page));
            }
            String rtCd = optionalString(root, "rt_cd");
            String msgCd = optionalString(root, "msg_cd");
            if (rtCd == null) {
                return PageEnvelope.failure(new BrokerOrderInquiryResult.InvalidResponse("REQUIRED_FIELD_MISSING", "rt_cd", page));
            }
            if (!"0".equals(rtCd)) {
                return new PageEnvelope(rtCd, msgCd, objectMapper.createArrayNode(), optionalString(root, "ctx_area_fk100"),
                        optionalString(root, "ctx_area_nk100"), null);
            }
            JsonNode output = root.get("output1");
            if (output == null || !output.isArray()) {
                return PageEnvelope.failure(new BrokerOrderInquiryResult.InvalidResponse("REQUIRED_FIELD_MISSING", "output1", page));
            }
            return new PageEnvelope(rtCd, msgCd, output, emptyIfNull(optionalString(root, "ctx_area_fk100")),
                    emptyIfNull(optionalString(root, "ctx_area_nk100")), null);
        } catch (IOException | RuntimeException exception) {
            return PageEnvelope.failure(new BrokerOrderInquiryResult.InvalidResponse("MALFORMED_JSON", "body", page));
        }
    }

    private BrokerOrderSnapshot toSnapshot(ReconciliationContext context, JsonNode row, int page) {
        String orderId = requiredString(row, "odno", page);
        String symbol = requiredString(row, "pdno", page);
        String sideCode = requiredString(row, "sll_buy_dvsn_cd", page);
        OrderSide side = switch (sideCode) {
            case "01" -> OrderSide.SELL;
            case "02" -> OrderSide.BUY;
            default -> throw new PayloadFailure("UNSUPPORTED_SIDE_CODE", "sll_buy_dvsn_cd", true);
        };
        String orderTypeCode = optionalString(row, "ord_dvsn_cd");
        OrderType orderType = null;
        if (orderTypeCode != null) {
            orderType = switch (orderTypeCode) {
                case "00" -> OrderType.LIMIT;
                case "01" -> OrderType.MARKET;
                default -> throw new PayloadFailure("UNSUPPORTED_ORDER_TYPE_CODE", "ord_dvsn_cd", true);
            };
        }
        String canceledFlag = optionalString(row, "cncl_yn");
        BrokerCancellationState cancellationState = switch (canceledFlag == null ? "" : canceledFlag) {
            case "Y" -> BrokerCancellationState.CANCELED;
            case "N" -> BrokerCancellationState.NOT_CANCELED;
            case "" -> BrokerCancellationState.UNKNOWN;
            default -> throw new PayloadFailure("MALFORMED_ENUM_VALUE", "cncl_yn", false);
        };
        return new BrokerOrderSnapshot(
                context.brokerCode(), context.environment(), context.accountId(), orderId,
                meaningfulOrderId(optionalString(row, "orgn_odno")),
                requiredDate(row, "ord_dt", page), optionalString(row, "ord_gno_brno"), symbol, side, orderType,
                requiredLong(row, "ord_qty", page), requiredLong(row, "ord_unpr", page),
                requiredLong(row, "tot_ccld_qty", page), requiredLong(row, "tot_ccld_amt", page),
                optionalDecimal(row, "avg_prvs", page), requiredLong(row, "rmn_qty", page),
                optionalLong(row, "cnc_cfrm_qty", page), optionalLong(row, "rjct_qty", page),
                cancellationState, optionalString(row, "excg_id_dvsn_cd"), clock.instant()
        );
    }

    private static BrokerOrderInquiryResult selectSnapshot(List<BrokerOrderSnapshot> candidates, int pagesRead) {
        BrokerOrderSnapshot first = candidates.get(0);
        for (int index = 1; index < candidates.size(); index++) {
            if (!sameCumulativeOrder(first, candidates.get(index))) {
                return new BrokerOrderInquiryResult.Unsupported("MULTIPLE_ORDER_ROWS_FOR_ODNO", pagesRead);
            }
        }
        if (first.originalExternalOrderId() != null) {
            return new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_CORRECTION", pagesRead);
        }
        return new BrokerOrderInquiryResult.Found(first, pagesRead);
    }

    private static boolean sameCumulativeOrder(BrokerOrderSnapshot left, BrokerOrderSnapshot right) {
        boolean sameAverage = left.averageFillPrice() == null ? right.averageFillPrice() == null
                : right.averageFillPrice() != null && left.averageFillPrice().compareTo(right.averageFillPrice()) == 0;
        return sameAverage
                && Objects.equals(left.brokerCode(), right.brokerCode())
                && Objects.equals(left.environment(), right.environment())
                && Objects.equals(left.accountId(), right.accountId())
                && Objects.equals(left.externalOrderId(), right.externalOrderId())
                && Objects.equals(left.originalExternalOrderId(), right.originalExternalOrderId())
                && Objects.equals(left.tradeDate(), right.tradeDate())
                && Objects.equals(left.orderBranchCode(), right.orderBranchCode())
                && Objects.equals(left.symbol(), right.symbol())
                && left.side() == right.side() && left.orderType() == right.orderType()
                && Objects.equals(left.orderedQuantity(), right.orderedQuantity())
                && Objects.equals(left.orderedPrice(), right.orderedPrice())
                && Objects.equals(left.totalFilledQuantity(), right.totalFilledQuantity())
                && Objects.equals(left.totalFilledAmount(), right.totalFilledAmount())
                && Objects.equals(left.brokerRemainingQuantity(), right.brokerRemainingQuantity())
                && Objects.equals(left.cancelConfirmedQuantity(), right.cancelConfirmedQuantity())
                && Objects.equals(left.rejectedQuantity(), right.rejectedQuantity())
                && left.cancellationState() == right.cancellationState()
                && Objects.equals(left.exchangeCode(), right.exchangeCode());
    }

    private static String transactionId(String environment, boolean olderThanThreeMonths) {
        if ("real".equals(environment)) {
            return olderThanThreeMonths ? "CTSC9215R" : "TTTC0081R";
        }
        return olderThanThreeMonths ? "VTSC9215R" : "VTTC0081R";
    }

    private static long requiredLong(JsonNode row, String field, int page) {
        String value = requiredString(row, field, page);
        try {
            long parsed = new BigDecimal(value).longValueExact();
            if (parsed < 0) {
                throw new ArithmeticException("negative");
            }
            return parsed;
        } catch (NumberFormatException | ArithmeticException exception) {
            throw new PayloadFailure("MALFORMED_NUMERIC", field, false);
        }
    }

    private static Long optionalLong(JsonNode row, String field, int page) {
        String value = optionalString(row, field);
        if (value == null) {
            return null;
        }
        try {
            long parsed = new BigDecimal(value).longValueExact();
            if (parsed < 0) {
                throw new ArithmeticException("negative");
            }
            return parsed;
        } catch (NumberFormatException | ArithmeticException exception) {
            throw new PayloadFailure("MALFORMED_NUMERIC", field, false);
        }
    }

    private static BigDecimal optionalDecimal(JsonNode row, String field, int page) {
        String value = optionalString(row, field);
        if (value == null) {
            return null;
        }
        try {
            BigDecimal parsed = new BigDecimal(value);
            if (parsed.signum() < 0) {
                throw new NumberFormatException("negative");
            }
            return parsed;
        } catch (NumberFormatException exception) {
            throw new PayloadFailure("MALFORMED_NUMERIC", field, false);
        }
    }

    private static LocalDate requiredDate(JsonNode row, String field, int page) {
        String value = requiredString(row, field, page);
        try {
            return LocalDate.parse(value, KIS_DATE);
        } catch (DateTimeParseException exception) {
            throw new PayloadFailure("MALFORMED_DATE", field, false);
        }
    }

    private static String requiredString(JsonNode row, String field, int page) {
        String value = optionalString(row, field);
        if (value == null) {
            throw new PayloadFailure("REQUIRED_FIELD_MISSING", field, false);
        }
        return value;
    }

    private static String optionalString(JsonNode row, String field) {
        JsonNode valueNode = row == null ? null : row.get(field);
        if (valueNode == null || valueNode.isNull()) {
            return null;
        }
        String value = valueNode.asText();
        return value == null || value.isBlank() ? null : value.trim();
    }

    private static String meaningfulOrderId(String value) {
        if (value == null || "0".equals(value) || "0000000000".equals(value)) {
            return null;
        }
        return value;
    }

    private static String emptyIfNull(String value) {
        return value == null ? "" : value;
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

    private record HttpReply(int status, String continuationFlag, String body) {
        private HttpReply {
            continuationFlag = continuationFlag == null ? "" : continuationFlag.trim().toUpperCase();
        }
    }

    private record PageEnvelope(
            String returnCode,
            String messageCode,
            JsonNode rows,
            String nextFk,
            String nextNk,
            BrokerOrderInquiryResult.InvalidResponse parseFailure
    ) {
        private static PageEnvelope failure(BrokerOrderInquiryResult.InvalidResponse failure) {
            return new PageEnvelope(null, null, null, "", "", failure);
        }
    }

    private static final class PayloadFailure extends RuntimeException {
        private final String code;
        private final String field;
        private final boolean unsupported;

        private PayloadFailure(String code, String field, boolean unsupported) {
            this.code = code;
            this.field = field;
            this.unsupported = unsupported;
        }

        private String code() { return code; }
        private String field() { return field; }
        private boolean unsupported() { return unsupported; }
    }
}
