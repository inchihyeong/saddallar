package com.ssafy._dollars.domain.investment_bank.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.catchThrowable;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.queryParam;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withUnauthorizedRequest;

import java.nio.charset.StandardCharsets;

import org.hamcrest.Matchers;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpMethod;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.client.ResponseActions;
import org.springframework.web.client.RestClient;

import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

class KisBalanceClientTest {

    private static final String REAL_BASE_URL = "https://kis.example";
    private static final String CANO = "01234567";
    private static final String APP_KEY = "PSTESTAPPKEY0000000001";
    private static final String TOKEN = "TEST-ACCESS-TOKEN";

    private MockRestServiceServer server;
    private KisBalanceClient client;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        client = new KisBalanceClient(builder, REAL_BASE_URL);
    }

    @Test
    void mapsSummaryAndHoldings() {
        expectBalance().andRespond(withSuccess(SUCCESS_BODY, MediaType.APPLICATION_JSON));

        KisBalanceSnapshot snapshot = fetch();

        assertThat(snapshot.cash()).isEqualTo(29_390L);
        assertThat(snapshot.settlementD1()).isEqualTo(29_390L);
        assertThat(snapshot.totalEvalAmount()).isEqualTo(29_995L);
        assertThat(snapshot.totalProfitLoss()).isEqualTo(-4L);
        assertThat(snapshot.holdings()).hasSize(1);
        KisBalanceSnapshot.Holding h = snapshot.holdings().get(0);
        assertThat(h.symbol()).isEqualTo("058820");
        assertThat(h.name()).isEqualTo("CMG제약");
        assertThat(h.qty()).isEqualTo(10L);
        // 💰 매도가능수량은 보유수량이 아니다. 픽스처가 둘을 다르게 둬서 잘못 읽으면 잡힌다.
        assertThat(h.sellableQty()).isEqualTo(8L);
        assertThat(h.profitLossRate()).isEqualTo(-0.65);
        server.verify();
    }

    @Test
    void sendsRealTrIdAndCredentialHeaders() {
        expectBalance()
                .andExpect(header("tr_id", "TTTC8434R"))
                .andExpect(header("appkey", APP_KEY))
                .andExpect(header("authorization", "Bearer " + TOKEN))
                .andExpect(queryParam("CANO", CANO))
                .andExpect(queryParam("ACNT_PRDT_CD", "01"))
                .andRespond(withSuccess(SUCCESS_BODY, MediaType.APPLICATION_JSON));

        fetch();
        server.verify();
    }

    @Test
    void rateLimitArrivesAsHttp500WithEgw00201() {
        // 💰 KIS 레이트리밋은 429 가 아니라 500 + msg_cd 다. 상태 코드만 보면 UNAVAILABLE 로 잘못 간다.
        expectBalance().andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR)
                .contentType(MediaType.APPLICATION_JSON)
                .body("{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00201\",\"msg1\":\"초당 거래건수를 초과하였습니다.\"}"));

        assertBusiness(ErrorCode.IB_RATE_LIMITED);
    }

    @Test
    void rateLimitAsHttp429AlsoMaps() {
        expectBalance().andRespond(withStatus(HttpStatus.TOO_MANY_REQUESTS));

        assertBusiness(ErrorCode.IB_RATE_LIMITED);
    }

    @Test
    void rateLimitInsideHttp200BodyAlsoMaps() {
        expectBalance().andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00201\",\"msg1\":\"x\"}", MediaType.APPLICATION_JSON));

        assertBusiness(ErrorCode.IB_RATE_LIMITED);
    }

    @Test
    void unauthorizedSignalsTokenRejectedForRetry() {
        // 사용자 오류가 아니라 서비스 계층이 재발급 후 1회 재시도하라는 신호다.
        expectBalance().andRespond(withUnauthorizedRequest());

        assertThatThrownBy(this::fetch).isInstanceOf(KisTokenRejectedException.class);
    }

    @Test
    void tokenExpiredCodeInBodyAlsoSignalsRetry() {
        expectBalance().andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00123\",\"msg1\":\"기간이 만료된 token 입니다.\"}",
                MediaType.APPLICATION_JSON));

        assertThatThrownBy(this::fetch).isInstanceOf(KisTokenRejectedException.class);
    }

    @Test
    void nonZeroReturnCodeIsUnavailable() {
        expectBalance().andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"OPSQ0001\",\"msg1\":\"x\"}", MediaType.APPLICATION_JSON));

        assertBusiness(ErrorCode.IB_UNAVAILABLE);
    }

    @Test
    void serverErrorWithoutRateLimitCodeIsUnavailable() {
        expectBalance().andRespond(withStatus(HttpStatus.BAD_GATEWAY).body("upstream down"));

        assertBusiness(ErrorCode.IB_UNAVAILABLE);
    }

    @Test
    void unknownEnvironmentIsRejectedWithoutCallingKis() {
        assertThatThrownBy(() -> client.fetch("prod", TOKEN, APP_KEY, "s", CANO, "01"))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_IB_ACCOUNT);
        server.verify(); // 요청이 하나도 없어야 한다
    }

    @Test
    void failuresNeverLeakAccountNumberOrCredentials() {
        // 🔒 CANO 는 쿼리 파라미터라 URL 에 들어간다. RestClient 예외를 그대로 던지면 메시지에 URL 이 실린다.
        expectBalance().andRespond(withStatus(HttpStatus.BAD_GATEWAY).body("upstream down"));

        Throwable thrown = catchThrowable(this::fetch);

        String text = String.valueOf(thrown) + String.valueOf(thrown.getMessage())
                + (thrown.getCause() == null ? "" : String.valueOf(thrown.getCause()));
        assertThat(text).doesNotContain(CANO).doesNotContain(APP_KEY).doesNotContain(TOKEN);
    }

    @Test
    void blankNumbersBecomeZeroInsteadOfCrashing() {
        // KIS 는 숫자를 문자열로 주고 가끔 빈 문자열이다.
        expectBalance().andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"msg_cd\":\"MCA00000\",\"msg1\":\"ok\","
                        + "\"output1\":[],\"output2\":[{\"dnca_tot_amt\":\"\",\"tot_evlu_amt\":\"abc\"}]}",
                MediaType.APPLICATION_JSON));

        KisBalanceSnapshot snapshot = fetch();

        assertThat(snapshot.cash()).isZero();
        assertThat(snapshot.totalEvalAmount()).isZero();
        assertThat(snapshot.holdings()).isEmpty();
    }

    // --- helpers ---------------------------------------------------------

    private KisBalanceSnapshot fetch() {
        return client.fetch("real", TOKEN, APP_KEY, "TESTSECRET", CANO, "01");
    }

    private ResponseActions expectBalance() {
        return server.expect(requestTo(Matchers.startsWith(
                        REAL_BASE_URL + "/uapi/domestic-stock/v1/trading/inquire-balance")))
                .andExpect(method(HttpMethod.GET));
    }

    private void assertBusiness(ErrorCode expected) {
        assertThatThrownBy(this::fetch)
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(expected);
    }

    /** 실계좌 응답 형태. 💰 hldg_qty(10) ≠ ord_psbl_qty(8) 로 둬서 필드 혼동을 잡는다. */
    private static final String SUCCESS_BODY = new String(("""
            {
              "rt_cd": "0", "msg_cd": "KIOK0510", "msg1": "조회가 완료되었습니다",
              "output1": [{
                "pdno": "058820", "prdt_name": "CMG제약",
                "hldg_qty": "10", "ord_psbl_qty": "8",
                "pchs_avg_pric": "609.0000", "prpr": "605",
                "pchs_amt": "609", "evlu_amt": "605",
                "evlu_pfls_amt": "-4", "evlu_pfls_rt": "-0.65",
                "ctx_area_fk100": "should-be-ignored"
              }],
              "output2": [{
                "dnca_tot_amt": "29390", "nxdy_excc_amt": "29390", "prvs_rcdl_excc_amt": "29390",
                "tot_evlu_amt": "29995", "pchs_amt_smtl_amt": "609",
                "evlu_pfls_smtl_amt": "-4", "nass_amt": "29995",
                "asst_icdc_erng_rt": "0.00"
              }]
            }
            """).getBytes(StandardCharsets.UTF_8), StandardCharsets.UTF_8);
}
