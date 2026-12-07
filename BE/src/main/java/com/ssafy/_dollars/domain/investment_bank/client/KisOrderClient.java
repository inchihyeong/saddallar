package com.ssafy._dollars.domain.investment_bank.client;

import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;

/** Places one domestic-stock cash order. Implementations must never log credentials or payloads. */
public interface KisOrderClient {

    KisOrderResult placeOrder(KisOrderRequest request);

    record KisOrderRequest(
            String tradingEnvironment,
            String accessToken,
            String appKey,
            String secretKey,
            String accountNumber,
            String accountProductCode,
            String symbol,
            OrderSide side,
            Integer quantity,
            OrderType orderType,
            Long price
    ) {

        @Override
        public String toString() {
            return "KisOrderRequest["
                    + "tradingEnvironment=" + tradingEnvironment
                    + ", accessToken=<redacted>"
                    + ", appKey=<redacted>"
                    + ", secretKey=<redacted>"
                    + ", accountNumber=<redacted>"
                    + ", accountProductCode=<redacted>"
                    + ", symbol=" + symbol
                    + ", side=" + side
                    + ", quantity=" + quantity
                    + ", orderType=" + orderType
                    + ", price=" + price + ']';
        }
    }

    record KisOrderResult(Status status, String externalOrderId, String failureCode) {

        public enum Status {
            SUBMITTED,
            BROKER_REJECTED,
            UNKNOWN
        }

        public static KisOrderResult submitted(String externalOrderId) {
            return new KisOrderResult(Status.SUBMITTED, externalOrderId, null);
        }

        public static KisOrderResult brokerRejected(String failureCode) {
            return new KisOrderResult(Status.BROKER_REJECTED, null, failureCode);
        }

        public static KisOrderResult unknown(String failureCode) {
            return new KisOrderResult(Status.UNKNOWN, null, failureCode);
        }
    }
}
