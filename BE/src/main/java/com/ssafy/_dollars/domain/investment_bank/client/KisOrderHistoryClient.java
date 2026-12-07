package com.ssafy._dollars.domain.investment_bank.client;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.ResponseEntity;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.extern.slf4j.Slf4j;

@Component
@Slf4j
public class KisOrderHistoryClient {

    private static final String TARGET = "KIS";
    private static final String OPERATION = "INQUIRE_DAILY_CCLD";

    private static final String REAL_ENVIRONMENT = "real";
    private static final String DEMO_ENVIRONMENT = "demo";
    private static final String DEMO_BASE_URL = "https://openapivts.koreainvestment.com:29443";
    private static final String HISTORY_PATH = "/uapi/domestic-stock/v1/trading/inquire-daily-ccld";
    private static final String REAL_TR_ID = "TTTC0081R";
    private static final String DEMO_TR_ID = "VTTC0081R";

    private static final String CONTINUATION_HEADER = "tr_cont";
    private static final List<String> HAS_NEXT_PAGE = List.of("F", "M");
    static final int MAX_PAGES = 10;

    private static final List<String> RATE_LIMIT_CODES = List.of("EGW00201", "EGW00215", "EGW00133");
    private static final List<String> TOKEN_EXPIRED_CODES = List.of("EGW00123");

    private final Map<String, KisEnvironment> environments;

    @Autowired
    public KisOrderHistoryClient(
            RestClient.Builder builder,
            @Value("${ib.kis.base-url}") String realBaseUrl,
            @Value("${ib.kis.connect-timeout:3s}") Duration connectTimeout,
            @Value("${ib.kis.read-timeout:10s}") Duration readTimeout
    ) {
        this(builder, realBaseUrl, connectTimeout, readTimeout, true);
    }

    KisOrderHistoryClient(RestClient.Builder builder, String realBaseUrl) {
        this(builder, realBaseUrl, null, null, false);
    }

    private KisOrderHistoryClient(
            RestClient.Builder builder,
            String realBaseUrl,
            Duration connectTimeout,
            Duration readTimeout,
            boolean configureTimeouts
    ) {
        this.environments = Map.of(
                REAL_ENVIRONMENT, new KisEnvironment(
                        buildClient(builder, realBaseUrl, connectTimeout, readTimeout, configureTimeouts), REAL_TR_ID),
                DEMO_ENVIRONMENT, new KisEnvironment(
                        buildClient(builder, DEMO_BASE_URL, connectTimeout, readTimeout, configureTimeouts), DEMO_TR_ID)
        );
    }

    public List<KisDailyOrder> fetch(
            String tradingEnvironment,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode,
            String startDate,
            String endDate
    ) {
        KisEnvironment environment = environments.get(tradingEnvironment);
        if (environment == null) {
            throw new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);
        }

        long startedAt = System.nanoTime();
        List<KisDailyOrder> orders = new ArrayList<>();
        String fk = "";
        String nk = "";
        String continuation = "";

        for (int page = 0; page < MAX_PAGES; page++) {
            ResponseEntity<KisHistoryResponse> entity = request(
                    environment, accessToken, appKey, secretKey, accountNumber, accountProductCode,
                    startDate, endDate, fk, nk, continuation, startedAt);
            KisHistoryResponse response = entity.getBody();
            verify(response, startedAt);

            if (response.rows() != null) {
                response.rows().stream().map(KisOrderHistoryClient::toOrder).forEach(orders::add);
            }

            String next = entity.getHeaders().getFirst(CONTINUATION_HEADER);
            String nextNk = response.nk();
            if (next == null || !HAS_NEXT_PAGE.contains(next.trim()) || nextNk == null || nextNk.isBlank()) {
                logSuccess(startedAt, page + 1, orders.size());
                return orders;
            }
            fk = response.fk() == null ? "" : response.fk();
            nk = nextNk;
            continuation = "N";
        }

        logSuccess(startedAt, MAX_PAGES, orders.size());
        return orders;
    }

    private ResponseEntity<KisHistoryResponse> request(
            KisEnvironment environment,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode,
            String startDate,
            String endDate,
            String fk,
            String nk,
            String continuation,
            long startedAt
    ) {
        try {
            return environment.client().get()
                    .uri(uriBuilder -> uriBuilder
                            .path(HISTORY_PATH)
                            .queryParam("CANO", accountNumber)
                            .queryParam("ACNT_PRDT_CD", accountProductCode)
                            .queryParam("INQR_STRT_DT", startDate)
                            .queryParam("INQR_END_DT", endDate)
                            .queryParam("SLL_BUY_DVSN_CD", "00")
                            .queryParam("CCLD_DVSN", "00")
                            .queryParam("INQR_DVSN", "00")
                            .queryParam("INQR_DVSN_3", "00")
                            .queryParam("PDNO", "")
                            .queryParam("ORD_GNO_BRNO", "")
                            .queryParam("ODNO", "")
                            .queryParam("INQR_DVSN_1", "")
                            .queryParam("EXCG_ID_DVSN_CD", "KRX")
                            .queryParam("CTX_AREA_FK100", fk)
                            .queryParam("CTX_AREA_NK100", nk)
                            .build())
                    .header(HttpHeaders.AUTHORIZATION, "Bearer " + accessToken)
                    .header("appkey", appKey)
                    .header("appsecret", secretKey)
                    .header("tr_id", environment.trId())
                    .header("tr_cont", continuation)
                    .header("custtype", "P")
                    .retrieve()
                    .toEntity(KisHistoryResponse.class);
        } catch (HttpStatusCodeException exception) {
            String body = exception.getResponseBodyAsString();
            if (containsAny(body, RATE_LIMIT_CODES) || exception.getStatusCode().value() == 429) {
                logFailure(startedAt, "RATE_LIMITED", exception.getStatusCode());
                throw new BusinessException(ErrorCode.IB_RATE_LIMITED);
            }
            if (exception.getStatusCode().value() == 401 || containsAny(body, TOKEN_EXPIRED_CODES)) {
                logFailure(startedAt, "TOKEN_REJECTED", exception.getStatusCode());
                throw new KisTokenRejectedException();
            }
            if (exception instanceof HttpClientErrorException) {
                logFailure(startedAt, "CLIENT_ERROR", exception.getStatusCode());
                throw new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);
            }
            logFailure(startedAt, "SERVER_ERROR", exception.getStatusCode());
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        } catch (ResourceAccessException exception) {
            logFailure(startedAt, "TIMEOUT_OR_CONNECT", null);
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        } catch (RestClientException exception) {
            logFailure(startedAt, "UNAVAILABLE", null);
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        }
    }

    private void verify(KisHistoryResponse response, long startedAt) {
        if (response != null && "0".equals(response.returnCode())) {
            return;
        }
        String messageCode = response == null ? null : response.messageCode();
        if (messageCode != null && RATE_LIMIT_CODES.contains(messageCode)) {
            logFailure(startedAt, "RATE_LIMITED", null);
            throw new BusinessException(ErrorCode.IB_RATE_LIMITED);
        }
        if (messageCode != null && TOKEN_EXPIRED_CODES.contains(messageCode)) {
            logFailure(startedAt, "TOKEN_REJECTED", null);
            throw new KisTokenRejectedException();
        }
        logFailure(startedAt, "RT_CD_" + (response == null ? "NULL" : response.returnCode()), null);
        throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
    }

    private static KisDailyOrder toOrder(KisHistoryResponse.Row row) {
        return new KisDailyOrder(
                trim(row.orderNumber()),
                trim(row.originalOrderNumber()),
                trim(row.symbol()),
                trim(row.name()),
                trim(row.sideCode()),
                trim(row.orderTypeCode()),
                parseLong(row.orderQty()),
                parseLong(row.filledQty()),
                parseLong(row.remainQty()),
                parseLong(row.rejectedQty()),
                "Y".equals(trim(row.canceled())),
                parseLong(row.orderPrice()),
                parseLong(row.avgFillPrice()),
                parseLong(row.filledAmount()),
                trim(row.orderDate()),
                trim(row.orderTime())
        );
    }

    private static String trim(String value) {
        return value == null ? "" : value.trim();
    }

    private static long parseLong(String value) {
        if (value == null || value.isBlank()) {
            return 0L;
        }
        try {
            return (long) Double.parseDouble(value.trim());
        } catch (NumberFormatException exception) {
            return 0L;
        }
    }

    private static boolean containsAny(String body, List<String> codes) {
        if (body == null) {
            return false;
        }
        return codes.stream().anyMatch(body::contains);
    }

    private void logSuccess(long startedAt, int pages, int rows) {
        long elapsedMs = elapsedMs(startedAt);
        log.atInfo()
                .addKeyValue("event", "external_api_completed")
                .addKeyValue("target", TARGET)
                .addKeyValue("operation", OPERATION)
                .addKeyValue("result", "success")
                .addKeyValue("pages", pages)
                .addKeyValue("rows", rows)
                .addKeyValue("elapsedMs", elapsedMs)
                .log("event=external_api_completed target={} operation={} result=success pages={} rows={} elapsedMs={}",
                        TARGET, OPERATION, pages, rows, elapsedMs);
    }

    private void logFailure(long startedAt, String reason, HttpStatusCode status) {
        long elapsedMs = elapsedMs(startedAt);
        log.atWarn()
                .addKeyValue("event", "external_api_failed")
                .addKeyValue("target", TARGET)
                .addKeyValue("operation", OPERATION)
                .addKeyValue("result", "failed")
                .addKeyValue("reason", reason)
                .addKeyValue("status", status == null ? null : status.value())
                .addKeyValue("elapsedMs", elapsedMs)
                .log("event=external_api_failed target={} operation={} result=failed reason={} elapsedMs={}",
                        TARGET, OPERATION, reason, elapsedMs);
    }

    private static long elapsedMs(long startedAt) {
        return TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - startedAt);
    }

    private static RestClient buildClient(
            RestClient.Builder builder, String baseUrl,
            Duration connectTimeout, Duration readTimeout, boolean configureTimeouts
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

    private record KisEnvironment(RestClient client, String trId) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    record KisHistoryResponse(
            @JsonProperty("rt_cd") String returnCode,
            @JsonProperty("msg_cd") String messageCode,
            @JsonProperty("msg1") String message,
            @JsonProperty("ctx_area_fk100") String fk,
            @JsonProperty("ctx_area_nk100") String nk,
            @JsonProperty("output1") List<Row> rows
    ) {

        @JsonIgnoreProperties(ignoreUnknown = true)
        record Row(
                @JsonProperty("odno") String orderNumber,
                @JsonProperty("orgn_odno") String originalOrderNumber,
                @JsonProperty("pdno") String symbol,
                @JsonProperty("prdt_name") String name,
                @JsonProperty("sll_buy_dvsn_cd") String sideCode,
                @JsonProperty("ord_dvsn_cd") String orderTypeCode,
                @JsonProperty("ord_qty") String orderQty,
                @JsonProperty("tot_ccld_qty") String filledQty,
                @JsonProperty("rmn_qty") String remainQty,
                @JsonProperty("rjct_qty") String rejectedQty,
                @JsonProperty("cncl_yn") String canceled,
                @JsonProperty("ord_unpr") String orderPrice,
                @JsonProperty("avg_prvs") String avgFillPrice,
                @JsonProperty("tot_ccld_amt") String filledAmount,
                @JsonProperty("ord_dt") String orderDate,
                @JsonProperty("ord_tmd") String orderTime
        ) {
        }
    }
}
