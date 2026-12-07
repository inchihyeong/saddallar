package com.ssafy._dollars.domain.investment_bank.client;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.assertj.core.api.Assertions.catchThrowable;
import static org.springframework.test.web.client.ExpectedCount.times;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.queryParam;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withUnauthorizedRequest;

import java.util.List;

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

class KisOrderHistoryClientTest {

    private static final String REAL_BASE_URL = "https://kis.example";
    private static final String CANO = "01234567";
    private static final String APP_KEY = "PSTESTAPPKEY0000000001";
    private static final String TOKEN = "TEST-ACCESS-TOKEN";

    private MockRestServiceServer server;
    private KisOrderHistoryClient client;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        client = new KisOrderHistoryClient(builder, REAL_BASE_URL);
    }

    @Test
    void sendsRealTrIdPeriodAndAllOrdersFilter() {
        expectHistory()
                .andExpect(header("tr_id", "TTTC0081R"))
                .andExpect(header("appkey", APP_KEY))
                .andExpect(header("authorization", "Bearer " + TOKEN))
                .andExpect(queryParam("CANO", CANO))
                .andExpect(queryParam("ACNT_PRDT_CD", "01"))
                .andExpect(queryParam("INQR_STRT_DT", "20260915"))
                .andExpect(queryParam("INQR_END_DT", "20260921"))
                .andExpect(queryParam("CCLD_DVSN", "00"))
                .andExpect(queryParam("INQR_DVSN", "00"))
                .andExpect(queryParam("EXCG_ID_DVSN_CD", "KRX"))
                .andRespond(withSuccess(body(ROW_PARTIAL, "", ""), MediaType.APPLICATION_JSON));

        fetch();
        server.verify();
    }

    @Test
    void mapsRowFields() {
        expectHistory().andRespond(withSuccess(body(ROW_PARTIAL, "", ""), MediaType.APPLICATION_JSON));

        List<KisDailyOrder> orders = fetch();

        assertThat(orders).hasSize(1);
        KisDailyOrder order = orders.get(0);
        assertThat(order.orderNumber()).isEqualTo("0016300100");
        assertThat(order.originalOrderNumber()).isEmpty();
        assertThat(order.symbol()).isEqualTo("058820");
        assertThat(order.name()).isEqualTo("CMG제약");
        assertThat(order.sideCode()).isEqualTo("02");
        assertThat(order.orderTypeCode()).isEqualTo("00");
        assertThat(order.orderQty()).isEqualTo(3L);
        assertThat(order.filledQty()).isEqualTo(1L);
        assertThat(order.remainQty()).isEqualTo(2L);
        assertThat(order.canceled()).isFalse();
        assertThat(order.orderPrice()).isEqualTo(605L);
        assertThat(order.avgFillPrice()).isEqualTo(605L);
        assertThat(order.orderDate()).isEqualTo("20260907");
        assertThat(order.orderTime()).isEqualTo("140102");
    }

    @Test
    void readsCanceledFlag() {
        expectHistory().andRespond(withSuccess(body(ROW_CANCELED, "", ""), MediaType.APPLICATION_JSON));

        assertThat(fetch().get(0).canceled()).isTrue();
    }

    @Test
    void followsContinuationPages() {
        expectHistory()
                .andExpect(header("tr_cont", ""))
                .andExpect(queryParam("CTX_AREA_NK100", ""))
                .andRespond(withSuccess(body(ROW_PARTIAL, "FK1", "NK1"), MediaType.APPLICATION_JSON)
                        .header("tr_cont", "M"));
        expectHistory()
                .andExpect(header("tr_cont", "N"))
                .andExpect(queryParam("CTX_AREA_FK100", "FK1"))
                .andExpect(queryParam("CTX_AREA_NK100", "NK1"))
                .andRespond(withSuccess(body(ROW_CANCELED, "", ""), MediaType.APPLICATION_JSON)
                        .header("tr_cont", "D"));

        List<KisDailyOrder> orders = fetch();

        assertThat(orders).extracting(KisDailyOrder::orderNumber)
                .containsExactly("0016300100", "0016310200");
        server.verify();
    }

    @Test
    void stopsAfterMaxPages() {
        server.expect(times(KisOrderHistoryClient.MAX_PAGES), requestTo(Matchers.startsWith(
                        REAL_BASE_URL + "/uapi/domestic-stock/v1/trading/inquire-daily-ccld")))
                .andRespond(withSuccess(body(ROW_PARTIAL, "FK", "NK"), MediaType.APPLICATION_JSON)
                        .header("tr_cont", "M"));

        assertThat(fetch()).hasSize(KisOrderHistoryClient.MAX_PAGES);
        server.verify();
    }

    @Test
    void rateLimitArrivesAsHttp500WithEgw00201() {
        expectHistory().andRespond(withStatus(HttpStatus.INTERNAL_SERVER_ERROR)
                .contentType(MediaType.APPLICATION_JSON)
                .body("{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00201\",\"msg1\":\"x\"}"));

        assertBusiness(ErrorCode.IB_RATE_LIMITED);
    }

    @Test
    void rateLimitInsideHttp200BodyAlsoMaps() {
        expectHistory().andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00215\",\"msg1\":\"x\"}", MediaType.APPLICATION_JSON));

        assertBusiness(ErrorCode.IB_RATE_LIMITED);
    }

    @Test
    void unauthorizedSignalsTokenRejectedForRetry() {
        expectHistory().andRespond(withUnauthorizedRequest());

        assertThatThrownBy(this::fetch).isInstanceOf(KisTokenRejectedException.class);
    }

    @Test
    void nonZeroReturnCodeIsUnavailable() {
        expectHistory().andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"OPSQ0001\",\"msg1\":\"x\"}", MediaType.APPLICATION_JSON));

        assertBusiness(ErrorCode.IB_UNAVAILABLE);
    }

    @Test
    void unknownEnvironmentIsRejectedWithoutCallingKis() {
        assertThatThrownBy(() -> client.fetch("prod", TOKEN, APP_KEY, "s", CANO, "01", "20260921", "20260921"))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_IB_ACCOUNT);
        server.verify();
    }

    @Test
    void failuresNeverLeakAccountNumberOrCredentials() {
        expectHistory().andRespond(withStatus(HttpStatus.BAD_GATEWAY).body("upstream down"));

        Throwable thrown = catchThrowable(this::fetch);

        String text = String.valueOf(thrown) + String.valueOf(thrown.getMessage())
                + (thrown.getCause() == null ? "" : String.valueOf(thrown.getCause()));
        assertThat(text).doesNotContain(CANO).doesNotContain(APP_KEY).doesNotContain(TOKEN);
    }

    @Test
    void emptyHistoryReturnsEmptyList() {
        expectHistory().andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"msg_cd\":\"KIOK0560\",\"msg1\":\"ok\",\"output1\":[]}",
                MediaType.APPLICATION_JSON));

        assertThat(fetch()).isEmpty();
    }

    private List<KisDailyOrder> fetch() {
        return client.fetch("real", TOKEN, APP_KEY, "TESTSECRET", CANO, "01", "20260915", "20260921");
    }

    private ResponseActions expectHistory() {
        return server.expect(requestTo(Matchers.startsWith(
                        REAL_BASE_URL + "/uapi/domestic-stock/v1/trading/inquire-daily-ccld")))
                .andExpect(method(HttpMethod.GET));
    }

    private void assertBusiness(ErrorCode expected) {
        assertThatThrownBy(this::fetch)
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(expected);
    }

    private static String body(String row, String fk, String nk) {
        return """
                {
                  "rt_cd": "0", "msg_cd": "KIOK0560", "msg1": "조회가 완료되었습니다",
                  "ctx_area_fk100": "%s", "ctx_area_nk100": "%s",
                  "output1": [%s],
                  "output2": {"tot_ord_qty": "3", "tot_ccld_qty": "1"}
                }
                """.formatted(fk, nk, row);
    }

    private static final String ROW_PARTIAL = """
            {
              "ord_dt": "20260907", "ord_gno_brno": "*****", "odno": "0016300100", "orgn_odno": "",
              "ord_dvsn_name": "지정가", "sll_buy_dvsn_cd": "02", "sll_buy_dvsn_cd_name": "현금매수",
              "pdno": "058820", "prdt_name": "CMG제약", "ord_qty": "3", "ord_unpr": "605",
              "ord_tmd": "140102", "tot_ccld_qty": "1", "avg_prvs": "605", "cncl_yn": "",
              "tot_ccld_amt": "605", "ord_dvsn_cd": "00", "cncl_cfrm_qty": "0", "rmn_qty": "2",
              "rjct_qty": "0", "inqr_ip_addr": "***", "ctac_tlno": "***", "ordr_empno": "***"
            }
            """;

    private static final String ROW_CANCELED = """
            {
              "ord_dt": "20260907", "odno": "0016310200", "orgn_odno": "", "sll_buy_dvsn_cd": "02",
              "pdno": "058820", "prdt_name": "CMG제약", "ord_qty": "3", "ord_unpr": "602",
              "ord_tmd": "141530", "tot_ccld_qty": "1", "avg_prvs": "602", "cncl_yn": "Y",
              "tot_ccld_amt": "602", "ord_dvsn_cd": "00", "rmn_qty": "0", "rjct_qty": "0"
            }
            """;
}
