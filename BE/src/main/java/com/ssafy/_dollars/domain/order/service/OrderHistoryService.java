package com.ssafy._dollars.domain.order.service;

import java.time.Clock;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeParseException;
import java.util.List;
import java.util.Objects;

import org.springframework.stereotype.Service;

import com.ssafy._dollars.domain.account.crypto.CredentialEncryptionKeyRegistry;
import com.ssafy._dollars.domain.account.crypto.CredentialField;
import com.ssafy._dollars.domain.account.crypto.KisCredentialCrypto;
import com.ssafy._dollars.domain.account.entity.Account;
import com.ssafy._dollars.domain.account.repository.AccountRepository;
import com.ssafy._dollars.domain.account.service.KisTokenRefreshService;
import com.ssafy._dollars.domain.account.token.KisTokenStore;
import com.ssafy._dollars.domain.investment_bank.client.KisDailyOrder;
import com.ssafy._dollars.domain.investment_bank.client.KisOrderHistoryClient;
import com.ssafy._dollars.domain.investment_bank.client.KisTokenRejectedException;
import com.ssafy._dollars.domain.order.dto.request.OrderHistoryFilter;
import com.ssafy._dollars.domain.order.dto.response.OrderHistoryResponse;
import com.ssafy._dollars.domain.order.dto.response.OrderHistoryStatus;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

@Service
@Slf4j
@RequiredArgsConstructor
public class OrderHistoryService {

    public static final int MIN_DAYS = 1;
    // 주문체결조회 TR 이 3개월 이내만 조회한다. 그보다 오래된 주문은 다른 TR 이 필요하다.
    public static final int MAX_DAYS = 90;

    private static final short SUPPORTED_ENCRYPTION_FORMAT_VERSION = 1;
    private static final ZoneId MARKET_ZONE = ZoneId.of("Asia/Seoul");
    private static final DateTimeFormatter KIS_DATE = DateTimeFormatter.BASIC_ISO_DATE;
    private static final DateTimeFormatter KIS_DATE_TIME = DateTimeFormatter.ofPattern("yyyyMMddHHmmss");

    private final AccountRepository accountRepository;
    private final CredentialEncryptionKeyRegistry keyRegistry;
    private final KisCredentialCrypto crypto;
    private final KisTokenRefreshService tokenRefreshService;
    private final KisTokenStore tokenStore;
    private final KisOrderHistoryClient orderHistoryClient;
    private final Clock clock;

    public OrderHistoryResponse getHistory(Long userId, int days, OrderHistoryFilter filter) {
        if (days < MIN_DAYS || days > MAX_DAYS) {
            throw new BusinessException(ErrorCode.INVALID_INPUT);
        }
        LocalDate today = today();
        return getHistory(userId, today.minusDays(days - 1L), today, filter);
    }

    public OrderHistoryResponse getHistory(
            Long userId, LocalDate startDate, LocalDate endDate, OrderHistoryFilter filter
    ) {
        LocalDate today = today();
        if (startDate.isAfter(endDate)
                || endDate.isAfter(today)
                || startDate.isBefore(today.minusDays(MAX_DAYS - 1L))) {
            throw new BusinessException(ErrorCode.INVALID_INPUT);
        }

        Account account = accountRepository.findByUserId(userId)
                .orElseThrow(() -> new BusinessException(ErrorCode.RESOURCE_NOT_FOUND));

        List<KisDailyOrder> rows = withKis(userId, account, (token, credentials) ->
                fetch(account, token, credentials, startDate, endDate));

        List<OrderHistoryResponse.Item> orders = rows.stream()
                .map(OrderHistoryService::toItem)
                .filter(Objects::nonNull)
                .filter(item -> filter.includes(item.status()))
                .toList();
        return new OrderHistoryResponse(orders);
    }

    static OrderHistoryStatus statusOf(KisDailyOrder row) {
        if (row.canceled()) {
            return OrderHistoryStatus.CANCELLED;
        }
        if (row.rejectedQty() > 0) {
            return OrderHistoryStatus.REJECTED;
        }
        if (row.filledQty() <= 0) {
            return OrderHistoryStatus.PENDING;
        }
        if (row.filledQty() < row.orderQty()) {
            return OrderHistoryStatus.PARTIAL;
        }
        return OrderHistoryStatus.FILLED;
    }

    private static OrderHistoryResponse.Item toItem(KisDailyOrder row) {
        OrderSide side = sideOf(row.sideCode());
        if (side == null) {
            return null;
        }
        OrderType orderType = "01".equals(row.orderTypeCode()) ? OrderType.MARKET : OrderType.LIMIT;

        return new OrderHistoryResponse.Item(
                row.orderNumber(),
                row.originalOrderNumber().isEmpty() ? null : row.originalOrderNumber(),
                row.symbol(),
                row.name(),
                side,
                orderType,
                row.orderQty(),
                row.filledQty(),
                row.remainQty(),
                orderType == OrderType.MARKET || row.orderPrice() <= 0 ? null : row.orderPrice(),
                row.avgFillPrice() <= 0 ? null : row.avgFillPrice(),
                row.filledAmount(),
                statusOf(row),
                orderedAt(row.orderDate(), row.orderTime())
        );
    }

    private static OrderSide sideOf(String code) {
        return switch (code) {
            case "01" -> OrderSide.SELL;
            case "02" -> OrderSide.BUY;
            default -> null;
        };
    }

    private static LocalDateTime orderedAt(String date, String time) {
        if (date.length() != 8 || time.length() > 6) {
            return null;
        }
        String padded = "0".repeat(6 - time.length()) + time;
        try {
            return LocalDateTime.parse(date + padded, KIS_DATE_TIME)
                    .atZone(MARKET_ZONE)
                    .withZoneSameInstant(ZoneOffset.UTC)
                    .toLocalDateTime();
        } catch (DateTimeParseException exception) {
            return null;
        }
    }

    private LocalDate today() {
        return LocalDate.now(clock.withZone(MARKET_ZONE));
    }

    // 토큰이 거부되면 한 번만 새로 받아 다시 부른다.
    private <T> T withKis(Long userId, Account account, KisCall<T> call) {
        if (account.getEncryptionFormatVersion() == null
                || account.getEncryptionFormatVersion() != SUPPORTED_ENCRYPTION_FORMAT_VERSION) {
            throw new IllegalStateException("unsupported credential encryption format");
        }

        byte[] key = keyRegistry.getKey(account.getEncryptionKeyId());
        Credentials credentials = new Credentials(
                decrypt(key, account, account.getEncryptedAppKey(), CredentialField.APP_KEY),
                decrypt(key, account, account.getEncryptedSecretKey(), CredentialField.SECRET_KEY),
                decrypt(key, account, account.getEncryptedAccountNumber(), CredentialField.ACCOUNT_NUMBER)
        );

        String token = tokenRefreshService.refresh(userId);
        try {
            return call.apply(token, credentials);
        } catch (KisTokenRejectedException first) {
            log.atInfo()
                    .addKeyValue("event", "kis_token_rejected_retry")
                    .addKeyValue("userId", userId)
                    .log("KIS rejected cached token; refreshing once");
            tokenStore.delete(userId, account.getTradingEnvironment(), account.getAccountId());
            String fresh = tokenRefreshService.refresh(userId);
            try {
                return call.apply(fresh, credentials);
            } catch (KisTokenRejectedException second) {
                log.atWarn()
                        .addKeyValue("event", "kis_token_rejected_twice")
                        .addKeyValue("userId", userId)
                        .log("KIS rejected a freshly issued token");
                throw new BusinessException(ErrorCode.INVALID_IB_CREDENTIALS);
            }
        }
    }

    private interface KisCall<T> {
        T apply(String token, Credentials credentials);
    }

    private record Credentials(String appKey, String secretKey, String accountNumber) {
    }

    private List<KisDailyOrder> fetch(
            Account account, String token, Credentials credentials,
            LocalDate startDate, LocalDate endDate
    ) {
        return orderHistoryClient.fetch(
                account.getTradingEnvironment(),
                token,
                credentials.appKey(),
                credentials.secretKey(),
                credentials.accountNumber(),
                account.getAccountProductCode(),
                startDate.format(KIS_DATE),
                endDate.format(KIS_DATE)
        );
    }

    private String decrypt(byte[] key, Account account, byte[] stored, CredentialField field) {
        return crypto.decrypt(
                key,
                stored,
                account.getUserId(),
                account.getIbId(),
                account.getTradingEnvironment(),
                account.getAccountProductCode(),
                account.getEncryptionKeyId(),
                field
        );
    }
}
