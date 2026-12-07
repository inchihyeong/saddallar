package com.ssafy._dollars.domain.investment_bank.client;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.HttpStatusCodeException;
import org.springframework.web.client.ResourceAccessException;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientException;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.fasterxml.jackson.annotation.JsonProperty;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.extern.slf4j.Slf4j;

/**
 * KIS 잔고 조회(inquire-balance). 마이페이지 "보유 종목" 카드가 이걸 쓴다.
 *
 * <p>{@link KisValidator} 도 같은 API 를 부르지만 계좌 존재 확인용이라 {@code rt_cd} 만
 * 읽고 본문을 버린다. 여기는 본문을 전부 매핑한다. 파라미터·TR_ID 는 MCP 가 실계좌로
 * 검증한 값과 같다 ({@code AI/mcp-server/app/clients/kis.py}).</p>
 *
 * <p>🔒 <b>이 클래스 어디에도 CANO·appkey·토큰을 로그에 찍지 않는다.</b> CANO 는 쿼리
 * 파라미터라 URL 에 들어간다 — 예외 메시지에 URL 을 실으면 계좌번호가 나간다.
 * 그래서 {@link RestClientException} 을 그대로 던지지 않고 우리 예외로 바꾼다.</p>
 *
 * <p>💰 <b>KIS 레이트리밋은 HTTP 429 가 아니라 500 + {@code msg_cd=EGW00201} 로 온다</b>
 * (MCP 실측 2026-09-04). 5xx 를 먼저 UNAVAILABLE 로 보내면 재시도 가능한 오류가 영구
 * 오류로 매핑된다. 그래서 상태 코드보다 <b>본문의 msg_cd 를 먼저</b> 본다.</p>
 *
 * <p>💰 inquire-balance 는 연속조회 API 다 ({@code ctx_area_fk100}/{@code nk100}). 지금은
 * 첫 페이지만 읽는다 — 보유 종목이 한 페이지(약 50)를 넘으면 뒷 종목이 빠진다.
 * 개발 계좌에선 재현되지 않는다. MVP 범위로 명시한다.</p>
 */
@Component
@Slf4j
public class KisBalanceClient {

    private static final String TARGET = "KIS";
    private static final String OPERATION = "INQUIRE_BALANCE";

    private static final String REAL_ENVIRONMENT = "real";
    private static final String DEMO_ENVIRONMENT = "demo";
    private static final String DEMO_BASE_URL = "https://openapivts.koreainvestment.com:29443";
    private static final String BALANCE_PATH = "/uapi/domestic-stock/v1/trading/inquire-balance";
    private static final String REAL_TR_ID = "TTTC8434R";
    private static final String DEMO_TR_ID = "VTTC8434R";

    /**
     * 레이트리밋 코드 둘. EGW00201 은 초당 거래건수 초과(조회 API 에서 실측),
     * EGW00133 은 {@link KisValidator} 가 토큰 발급 경로에서 보던 값이다.
     */
    private static final List<String> RATE_LIMIT_CODES = List.of("EGW00201", "EGW00133");

    /**
     * 토큰 만료 코드. ⚠️ KIS 문서 기준이며 실계좌로 재현해 보지 못했다 — 만료된 토큰을
     * 만들려면 24시간을 기다려야 한다. HTTP 401 과 함께 본다.
     */
    private static final List<String> TOKEN_EXPIRED_CODES = List.of("EGW00123");

    private final Map<String, KisEnvironment> environments;

    @Autowired
    public KisBalanceClient(
            RestClient.Builder builder,
            @Value("${ib.kis.base-url}") String realBaseUrl,
            @Value("${ib.kis.connect-timeout:3s}") Duration connectTimeout,
            @Value("${ib.kis.read-timeout:10s}") Duration readTimeout
    ) {
        this(builder, realBaseUrl, connectTimeout, readTimeout, true);
    }

    /** 테스트용 — MockRestServiceServer 는 requestFactory 를 자기가 끼운다. */
    KisBalanceClient(RestClient.Builder builder, String realBaseUrl) {
        this(builder, realBaseUrl, null, null, false);
    }

    private KisBalanceClient(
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

    /**
     * 잔고를 조회한다.
     *
     * @throws KisTokenRejectedException 토큰이 거부됐다 — 호출자가 재발급 후 1회 재시도한다
     * @throws BusinessException         레이트리밋·KIS 장애·응답 실패
     */
    public KisBalanceSnapshot fetch(
            String tradingEnvironment,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode
    ) {
        KisEnvironment environment = environments.get(tradingEnvironment);
        if (environment == null) {
            throw new BusinessException(ErrorCode.INVALID_IB_ACCOUNT);
        }

        long startedAt = System.nanoTime();
        KisBalanceResponse response;
        try {
            response = environment.client().get()
                    .uri(uriBuilder -> uriBuilder
                            .path(BALANCE_PATH)
                            .queryParam("CANO", accountNumber)
                            .queryParam("ACNT_PRDT_CD", accountProductCode)
                            .queryParam("AFHR_FLPR_YN", "N")
                            .queryParam("OFL_YN", "")
                            .queryParam("INQR_DVSN", "02")
                            .queryParam("UNPR_DVSN", "01")
                            .queryParam("FUND_STTL_ICLD_YN", "N")
                            .queryParam("FNCG_AMT_AUTO_RDPT_YN", "N")
                            .queryParam("PRCS_DVSN", "01")
                            .queryParam("CTX_AREA_FK100", "")
                            .queryParam("CTX_AREA_NK100", "")
                            .build())
                    .header(HttpHeaders.AUTHORIZATION, "Bearer " + accessToken)
                    .header("appkey", appKey)
                    .header("appsecret", secretKey)
                    .header("tr_id", environment.trId())
                    .header("custtype", "P")
                    .retrieve()
                    .body(KisBalanceResponse.class);
        } catch (HttpStatusCodeException exception) {
            // 💰 상태 코드보다 본문 코드가 먼저다. 레이트리밋이 500 으로 온다.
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
            // 타임아웃·연결 실패. 🔒 exception 을 로그에 싣지 않는다 — URL 이 들어 있다.
            logFailure(startedAt, "TIMEOUT_OR_CONNECT", null);
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        } catch (RestClientException exception) {
            logFailure(startedAt, "UNAVAILABLE", null);
            throw new BusinessException(ErrorCode.IB_UNAVAILABLE);
        }

        if (response == null || !"0".equals(response.returnCode())) {
            // rt_cd 는 HTTP 200 안에서 갈린다. 여기서도 레이트리밋 코드가 올 수 있다.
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

        logSuccess(startedAt);
        return toSnapshot(response);
    }

    // --- 매핑 -------------------------------------------------------------

    private static KisBalanceSnapshot toSnapshot(KisBalanceResponse response) {
        KisBalanceResponse.Summary summary = (response.summaries() == null || response.summaries().isEmpty())
                ? KisBalanceResponse.Summary.EMPTY
                : response.summaries().get(0);
        List<KisBalanceSnapshot.Holding> holdings = response.holdings() == null
                ? List.of()
                : response.holdings().stream().map(KisBalanceClient::toHolding).toList();

        return new KisBalanceSnapshot(
                parseLong(summary.cash()),
                parseLong(summary.settlementD1()),
                parseLong(summary.settlementD2()),
                parseLong(summary.totalEvalAmount()),
                parseLong(summary.totalPurchaseAmount()),
                parseLong(summary.totalProfitLoss()),
                parseLong(summary.netAssetAmount()),
                holdings
        );
    }

    private static KisBalanceSnapshot.Holding toHolding(KisBalanceResponse.Holding row) {
        return new KisBalanceSnapshot.Holding(
                row.symbol(),
                row.name(),
                parseLong(row.qty()),
                parseLong(row.sellableQty()),
                parseLong(row.avgPrice()),
                parseLong(row.currentPrice()),
                parseLong(row.purchaseAmount()),
                parseLong(row.evalAmount()),
                parseLong(row.profitLoss()),
                parseDouble(row.profitLossRate())
        );
    }

    /** KIS 는 숫자를 문자열로 준다. {@code "253500"}, {@code "12.50"}, 빈 문자열도 온다. */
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

    private static double parseDouble(String value) {
        if (value == null || value.isBlank()) {
            return 0.0;
        }
        try {
            return Double.parseDouble(value.trim());
        } catch (NumberFormatException exception) {
            return 0.0;
        }
    }

    private static boolean containsAny(String body, List<String> codes) {
        if (body == null) {
            return false;
        }
        return codes.stream().anyMatch(body::contains);
    }

    // --- 로그 (KisValidator 와 같은 규약) ---------------------------------------

    private void logSuccess(long startedAt) {
        long elapsedMs = elapsedMs(startedAt);
        log.atInfo()
                .addKeyValue("event", "external_api_completed")
                .addKeyValue("target", TARGET)
                .addKeyValue("operation", OPERATION)
                .addKeyValue("result", "success")
                .addKeyValue("elapsedMs", elapsedMs)
                .log("event=external_api_completed target={} operation={} result=success elapsedMs={}",
                        TARGET, OPERATION, elapsedMs);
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

    // --- 내부 --------------------------------------------------------------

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

    /** KIS 원본 응답. 필드명은 KIS 그대로, 모르는 필드는 무시한다. */
    @JsonIgnoreProperties(ignoreUnknown = true)
    record KisBalanceResponse(
            @JsonProperty("rt_cd") String returnCode,
            @JsonProperty("msg_cd") String messageCode,
            @JsonProperty("msg1") String message,
            @JsonProperty("output1") List<Holding> holdings,
            @JsonProperty("output2") List<Summary> summaries
    ) {

        @JsonIgnoreProperties(ignoreUnknown = true)
        record Holding(
                @JsonProperty("pdno") String symbol,
                @JsonProperty("prdt_name") String name,
                @JsonProperty("hldg_qty") String qty,
                @JsonProperty("ord_psbl_qty") String sellableQty,
                @JsonProperty("pchs_avg_pric") String avgPrice,
                @JsonProperty("prpr") String currentPrice,
                @JsonProperty("pchs_amt") String purchaseAmount,
                @JsonProperty("evlu_amt") String evalAmount,
                @JsonProperty("evlu_pfls_amt") String profitLoss,
                @JsonProperty("evlu_pfls_rt") String profitLossRate
        ) {
        }

        @JsonIgnoreProperties(ignoreUnknown = true)
        record Summary(
                @JsonProperty("dnca_tot_amt") String cash,
                @JsonProperty("nxdy_excc_amt") String settlementD1,
                @JsonProperty("prvs_rcdl_excc_amt") String settlementD2,
                @JsonProperty("tot_evlu_amt") String totalEvalAmount,
                @JsonProperty("pchs_amt_smtl_amt") String totalPurchaseAmount,
                @JsonProperty("evlu_pfls_smtl_amt") String totalProfitLoss,
                @JsonProperty("nass_amt") String netAssetAmount
        ) {
            static final Summary EMPTY = new Summary(null, null, null, null, null, null, null);
        }
    }
}
