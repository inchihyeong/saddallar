package com.ssafy._dollars.domain.investment_bank.client;

import com.ssafy._dollars.domain.order.reconciliation.BrokerOrderSnapshot;

import java.time.LocalDate;

/** Typed read result; NotFound is intentionally distinct from all transport/protocol failures. */
public sealed interface BrokerOrderInquiryResult permits
        BrokerOrderInquiryResult.Found,
        BrokerOrderInquiryResult.NotFound,
        BrokerOrderInquiryResult.MissingExternalOrderId,
        BrokerOrderInquiryResult.InvalidResponse,
        BrokerOrderInquiryResult.BrokerError,
        BrokerOrderInquiryResult.TransportFailure,
        BrokerOrderInquiryResult.RateLimited,
        BrokerOrderInquiryResult.Unauthorized,
        BrokerOrderInquiryResult.HttpFailure,
        BrokerOrderInquiryResult.Unsupported,
        BrokerOrderInquiryResult.LocalFailure {

    record Found(BrokerOrderSnapshot snapshot, int pagesRead) implements BrokerOrderInquiryResult { }

    record NotFound(LocalDate queryTradeDate, int pagesRead) implements BrokerOrderInquiryResult { }

    record MissingExternalOrderId(Long orderId) implements BrokerOrderInquiryResult { }

    record InvalidResponse(String code, String field, int page) implements BrokerOrderInquiryResult { }

    record BrokerError(String returnCode, String messageCode, int page) implements BrokerOrderInquiryResult { }

    record TransportFailure(String exceptionType, Integer httpStatus, int pagesRead)
            implements BrokerOrderInquiryResult { }

    record RateLimited(String brokerCode, Integer httpStatus, int pagesRead) implements BrokerOrderInquiryResult { }

    record Unauthorized(Integer httpStatus, int pagesRead) implements BrokerOrderInquiryResult { }

    record HttpFailure(Integer httpStatus, int pagesRead) implements BrokerOrderInquiryResult { }

    record Unsupported(String code, int pagesRead) implements BrokerOrderInquiryResult { }

    record LocalFailure(String code) implements BrokerOrderInquiryResult { }
}
