package com.ssafy._dollars.domain.investment_bank.client;

import ch.qos.logback.classic.Level;
import ch.qos.logback.classic.Logger;
import ch.qos.logback.classic.spi.ILoggingEvent;
import ch.qos.logback.core.read.ListAppender;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.json.JsonCompareMode;
import org.springframework.test.web.client.MockRestServiceServer;
import org.springframework.web.client.RestClient;

import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.util.Map;
import java.util.stream.Collectors;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.content;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.header;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.headerDoesNotExist;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.method;
import static org.springframework.test.web.client.match.MockRestRequestMatchers.requestTo;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withServerError;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withException;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withStatus;
import static org.springframework.test.web.client.response.MockRestResponseCreators.withSuccess;
import static org.springframework.http.HttpMethod.POST;
import static org.springframework.http.HttpStatus.BAD_REQUEST;
import static org.springframework.http.HttpStatus.REQUEST_TIMEOUT;

class KisOrderRestClientTest {

    private KisOrderRestClient client;
    private MockRestServiceServer server;
    private final Logger logger = (Logger) LoggerFactory.getLogger(KisOrderRestClient.class);
    private ListAppender<ILoggingEvent> appender;
    private Level originalLevel;

    @BeforeEach
    void setUp() {
        RestClient.Builder builder = RestClient.builder();
        server = MockRestServiceServer.bindTo(builder).build();
        client = new KisOrderRestClient(builder, "https://kis.example");
        originalLevel = logger.getLevel();
        logger.setLevel(Level.DEBUG);
        appender = new ListAppender<>();
        appender.start();
        logger.addAppender(appender);
    }

    @AfterEach
    void tearDown() {
        logger.detachAppender(appender);
        appender.stop();
        logger.setLevel(originalLevel);
    }

    @Test
    void mapsKisSuccessToSubmittedAndUsesBuyTransactionId() {
        String expectedPayload = "{\"CANO\":\"01234567\",\"ACNT_PRDT_CD\":\"01\",\"PDNO\":\"005930\","
                + "\"ORD_DVSN\":\"00\",\"ORD_QTY\":\"1\",\"ORD_UNPR\":\"100\","
                + "\"EXCG_ID_DVSN_CD\":\"KRX\",\"SLL_TYPE\":\"\",\"CNDT_PRIC\":\"\"}";
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andExpect(method(POST))
                .andExpect(header(HttpHeaders.AUTHORIZATION, "Bearer access-token"))
                .andExpect(header("appkey", "app-key"))
                .andExpect(header("appsecret", "secret-key"))
                .andExpect(header("tr_id", "TTTC0012U"))
                .andExpect(header(HttpHeaders.CONTENT_TYPE, MediaType.APPLICATION_JSON_VALUE))
                .andExpect(header(HttpHeaders.CONTENT_LENGTH,
                        String.valueOf(expectedPayload.getBytes(StandardCharsets.UTF_8).length)))
                .andExpect(headerDoesNotExist(HttpHeaders.TRANSFER_ENCODING))
                .andExpect(content().string(expectedPayload))
                .andExpect(content().json("""
                        {
                          "CANO":"01234567",
                          "ACNT_PRDT_CD":"01",
                          "PDNO":"005930",
                          "ORD_DVSN":"00",
                          "ORD_QTY":"1",
                          "ORD_UNPR":"100",
                          "EXCG_ID_DVSN_CD":"KRX",
                          "SLL_TYPE":"",
                          "CNDT_PRIC":""
                        }
                        """, JsonCompareMode.STRICT))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{"ODNO":"12345"}}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.SUBMITTED);
        assertThat(result.externalOrderId()).isEqualTo("12345");
        assertThat(keyValues(diagnosticEvent()))
                .containsEntry("httpStatus", "200")
                .containsEntry("rtCd", "0")
                .containsEntry("msgCd", "0")
                .containsEntry("result", "SUBMITTED");
        server.verify();
    }

    @Test
    void usesRealSellTransactionId() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andExpect(method(POST))
                .andExpect(header("tr_id", "TTTC0011U"))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{"ODNO":"12345"}}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.SELL));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.SUBMITTED);
        server.verify();
    }

    @Test
    void usesDemoBuyAndSellTransactionIds() {
        server.expect(requestTo("https://openapivts.koreainvestment.com:29443"
                        + "/uapi/domestic-stock/v1/trading/order-cash"))
                .andExpect(header("tr_id", "VTTC0012U"))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{"ODNO":"demo-buy"}}
                        """, MediaType.APPLICATION_JSON));
        server.expect(requestTo("https://openapivts.koreainvestment.com:29443"
                        + "/uapi/domestic-stock/v1/trading/order-cash"))
                .andExpect(header("tr_id", "VTTC0011U"))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{"ODNO":"demo-sell"}}
                        """, MediaType.APPLICATION_JSON));

        assertThat(client.placeOrder(request("demo", OrderSide.BUY, OrderType.LIMIT, 100L)).status())
                .isEqualTo(KisOrderClient.KisOrderResult.Status.SUBMITTED);
        assertThat(client.placeOrder(request("demo", OrderSide.SELL, OrderType.LIMIT, 100L)).status())
                .isEqualTo(KisOrderClient.KisOrderResult.Status.SUBMITTED);
        server.verify();
    }

    @Test
    void usesMarketOrderDivisionAndZeroUnitPrice() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andExpect(content().json("""
                        {
                          "CANO":"01234567",
                          "ACNT_PRDT_CD":"01",
                          "PDNO":"005930",
                          "ORD_DVSN":"01",
                          "ORD_QTY":"1",
                          "ORD_UNPR":"0",
                          "EXCG_ID_DVSN_CD":"KRX",
                          "SLL_TYPE":"",
                          "CNDT_PRIC":""
                        }
                        """, JsonCompareMode.STRICT))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{"ODNO":"12345"}}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(
                request("real", OrderSide.BUY, OrderType.MARKET, 99999L)
        );

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.SUBMITTED);
        server.verify();
    }

    @Test
    void mapsUnstructuredHttp400ToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withStatus(BAD_REQUEST).body("invalid order"));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.SELL));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsUnclassifiedStructuredHttp400ToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withStatus(BAD_REQUEST)
                        .contentType(MediaType.APPLICATION_JSON)
                        .body("""
                                {"rt_cd":"1","msg_cd":"UNCLASSIFIED123"}
                                """));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsServerFailureToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withServerError());

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsHttpRequestTimeoutToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withStatus(REQUEST_TIMEOUT));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsHttpTooManyRequestsToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withStatus(org.springframework.http.HttpStatus.TOO_MANY_REQUESTS));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsSocketTimeoutToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withException(new SocketTimeoutException("deliberately not logged")));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsKisBusinessRejectionToRejected() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withSuccess("""
                        {"rt_cd":"1","msg_cd":"APBK0013"}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.BROKER_REJECTED);
        assertThat(result.failureCode()).isEqualTo("APBK0013");
        server.verify();
    }

    @Test
    void mapsUnclassifiedStructuredKisBusinessResponseToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withSuccess("""
                        {"rt_cd":"1","msg_cd":"UNCLASSIFIED123"}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        server.verify();
    }

    @Test
    void mapsAmbiguousKisBusinessResponseToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withSuccess("""
                        {"rt_cd":"1","msg_cd":"EGW00123"}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        assertThat(result.failureCode()).isEqualTo("KIS_ORDER_AMBIGUOUS");
        server.verify();
    }

    @Test
    void mapsSuccessfulResponseWithoutOrderNumberToUnknown() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withSuccess("""
                        {"rt_cd":"0","msg_cd":"0","output":{}}
                        """, MediaType.APPLICATION_JSON));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.UNKNOWN);
        assertThat(result.failureCode()).isEqualTo("KIS_ORDER_MISSING_ORDER_ID");
        server.verify();
    }

    @Test
    void logsOnlySafeDiagnosticMetadataForHttpBusinessRejection() {
        server.expect(requestTo("https://kis.example/uapi/domestic-stock/v1/trading/order-cash"))
                .andRespond(withStatus(BAD_REQUEST)
                        .contentType(MediaType.APPLICATION_JSON)
                        .body("""
                                {
                                  "rt_cd":"1",
                                  "msg_cd":"APBK0013",
                                  "msg1":"access-token app-key secret-key 01234567 must not be logged"
                                }
                                """));

        KisOrderClient.KisOrderResult result = client.placeOrder(request(OrderSide.BUY));

        assertThat(result.status()).isEqualTo(KisOrderClient.KisOrderResult.Status.BROKER_REJECTED);
        Map<String, String> fields = keyValues(diagnosticEvent());
        assertThat(fields)
                .containsEntry("event", "external_api_debug")
                .containsEntry("target", "KIS")
                .containsEntry("operation", "ORDER_CASH")
                .containsEntry("httpStatus", "400")
                .containsEntry("rtCd", "1")
                .containsEntry("msgCd", "APBK0013")
                .containsEntry("result", "REJECTED")
                .containsKey("exceptionType")
                .containsKey("elapsedMs");
        assertThat(diagnosticEvent().getFormattedMessage() + diagnosticEvent().getKeyValuePairs())
                .doesNotContain("access-token", "app-key", "secret-key", "01234567", "msg1");
        server.verify();
    }

    private KisOrderClient.KisOrderRequest request(OrderSide side) {
        return request("real", side, OrderType.LIMIT, 100L);
    }

    private KisOrderClient.KisOrderRequest request(
            String environment,
            OrderSide side,
            OrderType orderType,
            long price
    ) {
        return new KisOrderClient.KisOrderRequest(
                environment, "access-token", "app-key", "secret-key", "01234567", "01",
                "005930", side, 1, orderType, price
        );
    }

    private ILoggingEvent diagnosticEvent() {
        return appender.list.stream()
                .filter(event -> "external_api_debug".equals(keyValues(event).get("event")))
                .findFirst()
                .orElseThrow();
    }

    private Map<String, String> keyValues(ILoggingEvent event) {
        return event.getKeyValuePairs().stream()
                .collect(Collectors.toMap(pair -> pair.key, pair -> String.valueOf(pair.value)));
    }
}
