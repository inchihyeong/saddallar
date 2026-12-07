package com.ssafy._dollars.domain.order.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Optional;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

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

@ExtendWith(MockitoExtension.class)
class OrderHistoryServiceTest {

    private static final Long USER_ID = 42L;
    private static final Integer ACCOUNT_ID = 7;
    private static final byte[] KEY = new byte[32];
    private static final Clock EARLY_MORNING_KST =
            Clock.fixed(Instant.parse("2026-09-20T23:30:00Z"), ZoneOffset.UTC);

    @Mock AccountRepository accountRepository;
    @Mock CredentialEncryptionKeyRegistry keyRegistry;
    @Mock KisCredentialCrypto crypto;
    @Mock KisTokenRefreshService tokenRefreshService;
    @Mock KisTokenStore tokenStore;
    @Mock KisOrderHistoryClient orderHistoryClient;

    private OrderHistoryService service;
    private Account account;

    @BeforeEach
    void setUp() {
        service = new OrderHistoryService(
                accountRepository, keyRegistry, crypto, tokenRefreshService, tokenStore,
                orderHistoryClient, EARLY_MORNING_KST);
        account = Account.create(
                USER_ID, 1, "real", "01",
                new byte[29], new byte[29], new byte[36],
                (short) 1, "v1");
        ReflectionTestUtils.setField(account, "accountId", ACCOUNT_ID);
    }

    @Test
    @DisplayName("조회 기간은 한국 날짜 기준으로 계산한다")
    void usesKoreanDateForPeriod() {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("TOKEN-1");
        given(orderHistoryClient.fetch("real", "TOKEN-1", "APPKEY", "SECRET", "01234567", "01",
                "20260915", "20260921")).willReturn(List.of());

        OrderHistoryResponse response = service.getHistory(USER_ID, 7, OrderHistoryFilter.ALL);

        assertThat(response.orders()).isEmpty();
    }

    @Test
    @DisplayName("증권사 응답을 화면 형식으로 바꾸고 주문 시각을 UTC 로 돌려준다")
    void mapsRowsToResponse() {
        givenRows(row("0016300100", "02", "00", 3, 1, 2, 0, false, 605, 605, "140102"));

        OrderHistoryResponse.Item item = service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL).orders().get(0);

        assertThat(item.orderId()).isEqualTo("0016300100");
        assertThat(item.originalOrderId()).isNull();
        assertThat(item.side()).isEqualTo(OrderSide.BUY);
        assertThat(item.orderType()).isEqualTo(OrderType.LIMIT);
        assertThat(item.orderQty()).isEqualTo(3);
        assertThat(item.filledQty()).isEqualTo(1);
        assertThat(item.remainQty()).isEqualTo(2);
        assertThat(item.orderPrice()).isEqualTo(605L);
        assertThat(item.avgFillPrice()).isEqualTo(605L);
        assertThat(item.status()).isEqualTo(OrderHistoryStatus.PARTIAL);
        assertThat(item.orderedAt()).isEqualTo(LocalDateTime.of(2026, 9, 7, 5, 1, 2));
    }

    @Test
    @DisplayName("시장가 주문은 주문 가격이 없고 체결 전이면 평균 체결가도 없다")
    void marketOrderHasNoPrice() {
        givenRows(row("1", "01", "01", 1, 0, 1, 0, false, 0, 0, "93012"));

        OrderHistoryResponse.Item item = service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL).orders().get(0);

        assertThat(item.side()).isEqualTo(OrderSide.SELL);
        assertThat(item.orderType()).isEqualTo(OrderType.MARKET);
        assertThat(item.orderPrice()).isNull();
        assertThat(item.avgFillPrice()).isNull();
        assertThat(item.orderedAt()).isEqualTo(LocalDateTime.of(2026, 9, 7, 0, 30, 12));
    }

    @Test
    @DisplayName("일부 체결된 뒤 취소된 주문은 취소로 본다")
    void cancelWinsOverPartialFill() {
        assertThat(OrderHistoryService.statusOf(row("1", "02", "00", 3, 1, 0, 0, true, 602, 602, "141530")))
                .isEqualTo(OrderHistoryStatus.CANCELLED);
    }

    @Test
    @DisplayName("거부 수량이 있으면 거부로 본다")
    void rejectedQuantityMeansRejected() {
        assertThat(OrderHistoryService.statusOf(row("1", "02", "00", 1, 0, 0, 1, false, 600, 0, "142011")))
                .isEqualTo(OrderHistoryStatus.REJECTED);
    }

    @Test
    @DisplayName("체결 수량으로 접수·부분체결·체결 완료를 가른다")
    void filledQuantityDecidesStatus() {
        assertThat(OrderHistoryService.statusOf(row("1", "02", "00", 3, 0, 3, 0, false, 603, 0, "133200")))
                .isEqualTo(OrderHistoryStatus.PENDING);
        assertThat(OrderHistoryService.statusOf(row("1", "02", "00", 3, 1, 2, 0, false, 603, 603, "133200")))
                .isEqualTo(OrderHistoryStatus.PARTIAL);
        assertThat(OrderHistoryService.statusOf(row("1", "02", "00", 3, 3, 0, 0, false, 603, 603, "133200")))
                .isEqualTo(OrderHistoryStatus.FILLED);
    }

    @Test
    @DisplayName("미체결 필터는 부분체결을 포함하고 체결 필터는 완료만 준다")
    void filtersByStatus() {
        givenRows(
                row("pending", "02", "00", 3, 0, 3, 0, false, 603, 0, "133200"),
                row("partial", "02", "00", 3, 1, 2, 0, false, 603, 603, "133200"),
                row("filled", "02", "00", 1, 1, 0, 0, false, 608, 608, "133114"),
                row("canceled", "02", "00", 3, 1, 0, 0, true, 602, 602, "141530"));

        assertThat(service.getHistory(USER_ID, 1, OrderHistoryFilter.PENDING).orders())
                .extracting(OrderHistoryResponse.Item::orderId)
                .containsExactly("pending", "partial");
        assertThat(service.getHistory(USER_ID, 1, OrderHistoryFilter.FILLED).orders())
                .extracting(OrderHistoryResponse.Item::orderId)
                .containsExactly("filled");
        assertThat(service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL).orders()).hasSize(4);
    }

    @Test
    @DisplayName("알 수 없는 매매 구분은 목록에서 뺀다")
    void skipsUnknownSide() {
        givenRows(row("1", "99", "00", 1, 0, 1, 0, false, 600, 0, "133200"));

        assertThat(service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL).orders()).isEmpty();
    }

    @Test
    @DisplayName("조회 기간이 범위를 벗어나면 계좌를 읽지 않고 거절한다")
    void rejectsOutOfRangeDays() {
        assertThatThrownBy(() -> service.getHistory(USER_ID, 0, OrderHistoryFilter.ALL))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);
        assertThatThrownBy(() -> service.getHistory(USER_ID, 91, OrderHistoryFilter.ALL))
                .isInstanceOf(BusinessException.class);
        verifyNoInteractions(accountRepository, orderHistoryClient);
    }

    @Test
    @DisplayName("연결된 계좌가 없으면 404 로 알린다")
    void missingAccountIsNotFound() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND);
        verifyNoInteractions(orderHistoryClient);
    }

    @Test
    @DisplayName("토큰이 거부되면 한 번만 재발급해서 다시 조회한다")
    void retriesOnceWithFreshToken() {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("OLD", "NEW");
        given(orderHistoryClient.fetch(eq("real"), eq("OLD"), anyString(), anyString(), anyString(), anyString(),
                anyString(), anyString())).willThrow(new KisTokenRejectedException());
        given(orderHistoryClient.fetch(eq("real"), eq("NEW"), anyString(), anyString(), anyString(), anyString(),
                anyString(), anyString())).willReturn(List.of());

        assertThat(service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL).orders()).isEmpty();
        verify(tokenStore).delete(USER_ID, "real", ACCOUNT_ID);
    }

    @Test
    @DisplayName("새 토큰도 거부되면 키 오류로 알린다")
    void failsWhenFreshTokenIsAlsoRejected() {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("OLD", "NEW");
        given(orderHistoryClient.fetch(anyString(), anyString(), anyString(), anyString(), anyString(), anyString(),
                anyString(), anyString())).willThrow(new KisTokenRejectedException());

        assertThatThrownBy(() -> service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_IB_CREDENTIALS);
    }

    @Test
    @DisplayName("토큰이 정상이면 캐시를 지우지 않는다")
    void keepsTokenCacheOnSuccess() {
        givenRows();

        service.getHistory(USER_ID, 1, OrderHistoryFilter.ALL);

        verify(tokenStore, never()).delete(any(), anyString(), any());
    }

    @Test
    @DisplayName("날짜 구간은 한국 날짜 그대로 증권사에 넘긴다")
    void passesDateRangeToKis() {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("TOKEN-1");
        given(orderHistoryClient.fetch("real", "TOKEN-1", "APPKEY", "SECRET", "01234567", "01",
                "20260624", "20260710")).willReturn(List.of());

        service.getHistory(USER_ID, LocalDate.of(2026, 6, 24), LocalDate.of(2026, 7, 10), OrderHistoryFilter.ALL);

        verify(orderHistoryClient).fetch("real", "TOKEN-1", "APPKEY", "SECRET", "01234567", "01",
                "20260624", "20260710");
    }

    @Test
    @DisplayName("날짜 구간이 뒤집혔거나 미래이거나 3개월보다 오래되면 거절한다")
    void rejectsInvalidDateRange() {
        LocalDate today = LocalDate.of(2026, 9, 21);
        assertInvalid(today, today.minusDays(1));
        assertInvalid(today.minusDays(3), today.plusDays(1));
        assertInvalid(today.minusDays(90), today.minusDays(80));
        verifyNoInteractions(accountRepository, orderHistoryClient);
    }

    private void assertInvalid(LocalDate startDate, LocalDate endDate) {
        assertThatThrownBy(() -> service.getHistory(USER_ID, startDate, endDate, OrderHistoryFilter.ALL))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);
    }

    private void givenRows(KisDailyOrder... rows) {
        connectedAccount();
        given(tokenRefreshService.refresh(USER_ID)).willReturn("TOKEN-1");
        given(orderHistoryClient.fetch(eq("real"), eq("TOKEN-1"), anyString(), anyString(), anyString(), anyString(),
                anyString(), anyString())).willReturn(List.of(rows));
    }

    private void connectedAccount() {
        given(accountRepository.findByUserId(USER_ID)).willReturn(Optional.of(account));
        given(keyRegistry.getKey("v1")).willReturn(KEY);
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.APP_KEY))).willReturn("APPKEY");
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.SECRET_KEY))).willReturn("SECRET");
        given(crypto.decrypt(eq(KEY), any(), eq(USER_ID), eq(1), eq("real"), eq("01"), eq("v1"),
                eq(CredentialField.ACCOUNT_NUMBER))).willReturn("01234567");
    }

    private static KisDailyOrder row(
            String orderNumber, String side, String type, long orderQty, long filledQty, long remainQty,
            long rejectedQty, boolean canceled, long price, long avg, String time
    ) {
        return new KisDailyOrder(
                orderNumber, "", "058820", "CMG제약", side, type,
                orderQty, filledQty, remainQty, rejectedQty, canceled,
                price, avg, avg * filledQty, "20260907", time);
    }
}
