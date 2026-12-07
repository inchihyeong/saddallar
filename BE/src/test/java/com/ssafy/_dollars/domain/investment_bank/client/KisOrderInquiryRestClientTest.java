package com.ssafy._dollars.domain.investment_bank.client;

import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.reconciliation.BrokerCancellationState;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpreter;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotInterpretationResult;
import com.ssafy._dollars.domain.order.reconciliation.OrderSnapshotTransitionValidator;
import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshotValidator;
import com.ssafy._dollars.domain.order.reconciliation.ReconciliationContext;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpMethod;
import org.springframework.http.MediaType;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.test.web.client.ResponseActions;
import org.springframework.web.client.RestClient;

import java.io.IOException;
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.queryParam;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withException;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;

class KisOrderInquiryRestClientTest {

    private static final String BASE_URL = "https://kis.example";
    private static final String TOKEN = "test-access-token";
    private static final String APP_KEY = "test-app-key";
    private static final String SECRET = "test-secret";
    private static final String ACCOUNT_NUMBER = "12345678";
    private static final Clock CLOCK = Clock.fixed(Instant.parse("2026-09-22T16:00:00Z"), ZoneOffset.UTC);

    private MockRestServiceServer server;
    private KisOrderInquiryRestClient client;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        client = new KisOrderInquiryRestClient(builder, BASE_URL, CLOCK, 5);
    }

    @Test
    void mapsCumulativeSubmittedSnapshotAndUsesCurrentRealContract() {
        expectFirstPage("TTTC0081R")
                .andExpect(queryParam("CANO", ACCOUNT_NUMBER))
                .andExpect(queryParam("ACNT_PRDT_CD", "01"))
                .andExpect(queryParam("INQR_STRT_DT", "20260922"))
                .andExpect(queryParam("INQR_END_DT", "20260922"))
                .andExpect(queryParam("SLL_BUY_DVSN_CD", "00"))
                .andExpect(queryParam("PDNO", "005930"))
                .andExpect(queryParam("CCLD_DVSN", "00"))
                .andExpect(queryParam("INQR_DVSN", "00"))
                .andExpect(queryParam("INQR_DVSN_3", "00"))
                .andExpect(queryParam("ODNO", "0000001234"))
                .andExpect(queryParam("EXCG_ID_DVSN_CD", "KRX"))
                .andRespond(withSuccess(body(row()), MediaType.APPLICATION_JSON));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isInstanceOf(BrokerOrderInquiryResult.Found.class);
        BrokerOrderSnapshot snapshot = ((BrokerOrderInquiryResult.Found) result).snapshot();
        assertThat(snapshot.externalOrderId()).isEqualTo("0000001234");
        assertThat(snapshot.originalExternalOrderId()).isNull();
        assertThat(snapshot.tradeDate()).isEqualTo(LocalDate.of(2026, 9, 22));
        assertThat(snapshot.orderBranchCode()).isEqualTo("06010");
        assertThat(snapshot.side()).isEqualTo(OrderSide.BUY);
        assertThat(snapshot.orderType()).isEqualTo(OrderType.LIMIT);
        assertThat(snapshot.totalFilledQuantity()).isZero();
        assertThat(snapshot.totalFilledAmount()).isZero();
        assertThat(snapshot.averageFillPrice()).isNull();
        assertThat(snapshot.brokerRemainingQuantity()).isEqualTo(10L);
        assertThat(snapshot.cancellationState()).isEqualTo(BrokerCancellationState.NOT_CANCELED);
        server.verify();
    }

    @Test
    void usesDemoTransactionId() {
        expectRequest("VTTC0081R", false)
                .andRespond(withSuccess(body(row()), MediaType.APPLICATION_JSON));

        BrokerOrderInquiryResult result = inquire(context("demo", LocalDate.of(2026, 9, 22), "0000001234"));

        assertThat(result).isInstanceOf(BrokerOrderInquiryResult.Found.class);
        server.verify();
    }

    @Test
    void usesHistoricalReadTransactionForDateOlderThanThreeMonths() {
        expectRequest("CTSC9215R", false)
                .andExpect(queryParam("INQR_STRT_DT", "20260101"))
                .andRespond(withSuccess(body(row("20260101")), MediaType.APPLICATION_JSON));

        BrokerOrderInquiryResult result = inquire(context("real", LocalDate.of(2026, 1, 1), "0000001234"));

        assertThat(result).isInstanceOf(BrokerOrderInquiryResult.Found.class);
        server.verify();
    }

    @Test
    void targetOrderOnSecondPageIsFoundAndContinuationKeysAreForwarded() {
        HttpHeaders firstPageHeaders = new HttpHeaders();
        firstPageHeaders.set("tr_cont", "M");
        String first = "{\"rt_cd\":\"0\",\"ctx_area_fk100\":\"fk-1\",\"ctx_area_nk100\":\"nk-1\",\"output1\":[]}";
        expectRequest("TTTC0081R", false).andRespond(withSuccess(first, MediaType.APPLICATION_JSON).headers(firstPageHeaders));

        expectRequest("TTTC0081R", true)
                .andExpect(queryParam("CTX_AREA_FK100", "fk-1"))
                .andExpect(queryParam("CTX_AREA_NK100", "nk-1"))
                .andRespond(withSuccess(body(row()), MediaType.APPLICATION_JSON));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isInstanceOf(BrokerOrderInquiryResult.Found.class);
        assertThat(((BrokerOrderInquiryResult.Found) result).pagesRead()).isEqualTo(2);
        server.verify();
    }

    @Test
    void repeatedContinuationKeyFailsClosed() {
        HttpHeaders more = new HttpHeaders();
        more.set("tr_cont", "M");
        String bodyWithKey = "{\"rt_cd\":\"0\",\"ctx_area_fk100\":\"same-fk\",\"ctx_area_nk100\":\"same-nk\",\"output1\":[]}";
        expectRequest("TTTC0081R", false).andRespond(withSuccess(bodyWithKey, MediaType.APPLICATION_JSON).headers(more));
        HttpHeaders last = new HttpHeaders();
        last.set("tr_cont", "F");
        expectRequest("TTTC0081R", true).andRespond(withSuccess(bodyWithKey, MediaType.APPLICATION_JSON).headers(last));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isEqualTo(new BrokerOrderInquiryResult.Unsupported(
                "PAGINATION_CONTINUATION_KEY_REPEATED", 2));
        server.verify();
    }

    @Test
    void continuingPastConfiguredPageLimitIsUnsupported() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        client = new KisOrderInquiryRestClient(builder, BASE_URL, CLOCK, 1);
        HttpHeaders more = new HttpHeaders();
        more.set("tr_cont", "M");
        expectRequest("TTTC0081R", false).andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"ctx_area_fk100\":\"next-fk\",\"ctx_area_nk100\":\"next-nk\",\"output1\":[]}",
                MediaType.APPLICATION_JSON).headers(more));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isEqualTo(new BrokerOrderInquiryResult.Unsupported("PAGINATION_PAGE_LIMIT_EXCEEDED", 1));
        server.verify();
    }

    @Test
    void middlePageTransportFailureDoesNotBecomePartialSnapshot() {
        HttpHeaders more = new HttpHeaders();
        more.set("tr_cont", "M");
        expectRequest("TTTC0081R", false).andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"ctx_area_fk100\":\"fk-1\",\"ctx_area_nk100\":\"nk-1\",\"output1\":[" + row() + "]}",
                MediaType.APPLICATION_JSON).headers(more));
        expectRequest("TTTC0081R", true).andRespond(withException(new IOException("transport test")));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isInstanceOf(BrokerOrderInquiryResult.TransportFailure.class);
        assertThat(((BrokerOrderInquiryResult.TransportFailure) result).pagesRead()).isEqualTo(1);
        server.verify();
    }

    @Test
    void noRowsIsDistinctFromTransportFailure() {
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"output1\":[]}", MediaType.APPLICATION_JSON));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isEqualTo(new BrokerOrderInquiryResult.NotFound(LocalDate.of(2026, 9, 22), 1));
        server.verify();
    }

    @Test
    void missingOdnoNeverSearchesForSimilarCandidate() {
        BrokerOrderInquiryResult result = inquire(context("real", LocalDate.of(2026, 9, 22), null));

        assertThat(result).isEqualTo(new BrokerOrderInquiryResult.MissingExternalOrderId(41L));
        server.verify();
    }

    @Test
    void missingOrMalformedRequiredNumbersAreInvalidNotZero() {
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                body(row().replace("\"tot_ccld_amt\":\"0\",", "")), MediaType.APPLICATION_JSON));
        BrokerOrderInquiryResult missing = inquire(context());
        assertThat(missing).isEqualTo(new BrokerOrderInquiryResult.InvalidResponse(
                "REQUIRED_FIELD_MISSING", "tot_ccld_amt", 1));

        server.reset();
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                body(row().replace("\"ord_qty\":\"10\"", "\"ord_qty\":\"ten\"")), MediaType.APPLICATION_JSON));
        BrokerOrderInquiryResult malformed = inquire(context());
        assertThat(malformed).isEqualTo(new BrokerOrderInquiryResult.InvalidResponse(
                "MALFORMED_NUMERIC", "ord_qty", 1));
        server.verify();
    }

    @Test
    void blankOptionalNumbersAndAverageStayUnknown() {
        expectFirstPage("TTTC0081R").andRespond(withSuccess(body(row()), MediaType.APPLICATION_JSON));

        BrokerOrderSnapshot snapshot = ((BrokerOrderInquiryResult.Found) inquire(context())).snapshot();

        assertThat(snapshot.cancelConfirmedQuantity()).isNull();
        assertThat(snapshot.rejectedQuantity()).isNull();
        assertThat(snapshot.averageFillPrice()).isNull();
        server.verify();
    }

    @Test
    void correctionAndConflictingDuplicateRowsAreUnsupported() {
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                body(row().replace("\"orgn_odno\":\"0000000000\"", "\"orgn_odno\":\"0000001111\"")),
                MediaType.APPLICATION_JSON));
        assertThat(inquire(context())).isEqualTo(new BrokerOrderInquiryResult.Unsupported("UNSUPPORTED_CORRECTION", 1));

        server.reset();
        String changed = row().replace("\"rmn_qty\":\"10\"", "\"rmn_qty\":\"9\"");
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                "{\"rt_cd\":\"0\",\"output1\":[" + row() + "," + changed + "]}", MediaType.APPLICATION_JSON));
        assertThat(inquire(context())).isEqualTo(new BrokerOrderInquiryResult.Unsupported("MULTIPLE_ORDER_ROWS_FOR_ODNO", 1));
        server.verify();
    }

    @Test
    void rateLimitAndUnauthorizedAreTypedWithoutRetries() {
        expectFirstPage("TTTC0081R").andRespond(withSuccess(
                "{\"rt_cd\":\"1\",\"msg_cd\":\"EGW00201\"}", MediaType.APPLICATION_JSON));
        assertThat(inquire(context())).isEqualTo(new BrokerOrderInquiryResult.RateLimited("EGW00201", 200, 1));
        server.reset();
        expectFirstPage("TTTC0081R").andRespond(org.springframework.test.web.client.response.MockRestResponseCreators.withUnauthorizedRequest());
        assertThat(inquire(context())).isEqualTo(new BrokerOrderInquiryResult.Unauthorized(401, 1));
        server.verify();
    }

    @Test
    void unknownBrokerHttpFailureIsNotReportedAsNotFound() {
        expectFirstPage("TTTC0081R").andRespond(org.springframework.test.web.client.response.MockRestResponseCreators
                .withStatus(org.springframework.http.HttpStatus.BAD_GATEWAY).body("gateway"));

        BrokerOrderInquiryResult result = inquire(context());

        assertThat(result).isEqualTo(new BrokerOrderInquiryResult.TransportFailure("HTTP_502", 502, 1));
        server.verify();
    }

    @Test
    void interpreterHandlesPartialFilledAndFilledUsingCumulativeFacts() {
        OrderSnapshotInterpreter interpreter = interpreter();
        BrokerOrderSnapshot submitted = snapshot(0, 0, 10, null, "N", null);
        BrokerOrderSnapshot partial = snapshot(3, 210_000, 7, null, "N", "70000.0");
        BrokerOrderSnapshot filled = snapshot(10, 700_500, 0, null, "N", "70050.0");

        var submittedResult = interpreter.interpret(context(), submitted);
        var partialResult = interpreter.interpret(context(), partial);
        var filledResult = interpreter.interpret(context(), filled);

        assertThat(submittedResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) submittedResult).interpretation().targetStatus())
                .isEqualTo(com.ssafy._dollars.domain.order.entity.OrderStatus.SUBMITTED);
        assertThat(partialResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) partialResult).interpretation().targetStatus())
                .isEqualTo(com.ssafy._dollars.domain.order.entity.OrderStatus.PARTIALLY_FILLED);
        assertThat(filledResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) filledResult).interpretation().targetStatus())
                .isEqualTo(com.ssafy._dollars.domain.order.entity.OrderStatus.FILLED);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) filledResult).interpretation().averageFillPrice())
                .isEqualByComparingTo("70050.0");
    }

    @Test
    void interpreterRequiresConfirmedCancellationAndPreservesPriorFills() {
        OrderSnapshotInterpreter interpreter = interpreter();
        BrokerOrderSnapshot partialCancel = snapshot(3, 210_000, 0, 7L, "Y", "70000.0");
        BrokerOrderSnapshot fullCancel = snapshot(0, 0, 0, 10L, "Y", null);

        var partialResult = interpreter.interpret(context(), partialCancel);
        var fullResult = interpreter.interpret(context(), fullCancel);

        assertThat(partialResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        var partial = ((OrderSnapshotInterpretationResult.Interpreted) partialResult).interpretation();
        assertThat(partial.targetStatus()).isEqualTo(com.ssafy._dollars.domain.order.entity.OrderStatus.CANCELED);
        assertThat(partial.filledQuantity()).isEqualTo(3);
        assertThat(fullResult).isInstanceOf(OrderSnapshotInterpretationResult.Interpreted.class);
        assertThat(((OrderSnapshotInterpretationResult.Interpreted) fullResult).interpretation().targetStatus())
                .isEqualTo(com.ssafy._dollars.domain.order.entity.OrderStatus.CANCELED);
    }

    @Test
    void zeroRemainingWithoutCauseAndPartialRejectedQuantityAreNotTerminalized() {
        OrderSnapshotInterpreter interpreter = interpreter();
        var noCause = interpreter.interpret(context(), snapshot(3, 210_000, 0, null, "N", "70000"));
        BrokerOrderSnapshot rejected = new BrokerOrderSnapshot("KIS", "real", 7, "0000001234", null,
                LocalDate.of(2026, 9, 22), "06010", "005930", OrderSide.BUY, OrderType.LIMIT,
                10L, 70_000L, 0L, 0L, null, 8L, null, 2L,
                BrokerCancellationState.NOT_CANCELED, "KRX", CLOCK.instant());
        var rejection = interpreter.interpret(context(), rejected);

        assertThat(noCause).isEqualTo(new OrderSnapshotInterpretationResult.Unsupported("ZERO_REMAINING_WITHOUT_FINAL_CAUSE"));
        assertThat(rejection).isEqualTo(new OrderSnapshotInterpretationResult.Unsupported("UNCONFIRMED_REJECTION_SEMANTICS"));
    }

    private ResponseActions expectFirstPage(String trId) {
        return expectRequest(trId, false);
    }

    private ResponseActions expectRequest(String trId, boolean continuation) {
        String requestBase = trId.startsWith("V") ? "https://openapivts.koreainvestment.com:29443" : BASE_URL;
        var expectation = server.expect(requestTo(org.hamcrest.Matchers.startsWith(requestBase
                        + "/uapi/domestic-stock/v1/trading/inquire-daily-ccld")))
                .andExpect(method(HttpMethod.GET))
                .andExpect(header("tr_id", trId))
                .andExpect(header("authorization", "Bearer " + TOKEN))
                .andExpect(header("appkey", APP_KEY))
                .andExpect(header("appsecret", SECRET))
                .andExpect(queryParam("CANO", ACCOUNT_NUMBER));
        if (continuation) {
            expectation.andExpect(header("tr_cont", "N"));
        }
        return expectation;
    }

    private BrokerOrderInquiryResult inquire(ReconciliationContext context) {
        return client.inquire(context, TOKEN, APP_KEY, SECRET, ACCOUNT_NUMBER, "01");
    }

    private static ReconciliationContext context() {
        return context("real", LocalDate.of(2026, 9, 22), "0000001234");
    }

    private static ReconciliationContext context(String environment, LocalDate date, String orderId) {
        return new ReconciliationContext(41L, 7, environment, "KIS", date, null, orderId, "005930",
                OrderSide.BUY, OrderType.LIMIT, 10L, 70_000L,
                com.ssafy._dollars.domain.order.entity.OrderStatus.SUBMITTED, 0L, 0L, null, null);
    }

    private static OrderSnapshotInterpreter interpreter() {
        return new OrderSnapshotInterpreter(new BrokerOrderSnapshotValidator(), new OrderSnapshotTransitionValidator());
    }

    private static BrokerOrderSnapshot snapshot(
            long filled,
            long notional,
            long remaining,
            Long canceled,
            String canceledFlag,
            String average
    ) {
        return new BrokerOrderSnapshot("KIS", "real", 7, "0000001234", null,
                LocalDate.of(2026, 9, 22), "06010", "005930", OrderSide.BUY, OrderType.LIMIT,
                10L, 70_000L, filled, notional,
                average == null ? null : new java.math.BigDecimal(average), remaining, canceled, null,
                "Y".equals(canceledFlag) ? BrokerCancellationState.CANCELED
                        : "N".equals(canceledFlag) ? BrokerCancellationState.NOT_CANCELED : BrokerCancellationState.UNKNOWN,
                "KRX", CLOCK.instant());
    }

    private static String body(String orderRow) {
        return "{\"rt_cd\":\"0\",\"msg_cd\":\"MCA00000\",\"ctx_area_fk100\":\"\","
                + "\"ctx_area_nk100\":\"\",\"output1\":[" + orderRow + "],\"output2\":{}}";
    }

    private static String row() {
        return row("20260922");
    }

    private static String row(String date) {
        return "{\"ord_dt\":\"" + date + "\",\"ord_gno_brno\":\"06010\",\"odno\":\"0000001234\","
                + "\"orgn_odno\":\"0000000000\",\"pdno\":\"005930\",\"sll_buy_dvsn_cd\":\"02\","
                + "\"ord_dvsn_cd\":\"00\",\"ord_qty\":\"10\",\"ord_unpr\":\"70000\","
                + "\"tot_ccld_qty\":\"0\",\"tot_ccld_amt\":\"0\",\"avg_prvs\":\"\","
                + "\"rmn_qty\":\"10\",\"cnc_cfrm_qty\":\"\",\"rjct_qty\":\"\","
                + "\"cncl_yn\":\"N\",\"excg_id_dvsn_cd\":\"KRX\"}";
    }
}
