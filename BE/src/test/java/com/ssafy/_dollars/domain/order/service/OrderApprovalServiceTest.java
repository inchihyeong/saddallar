package com.ssafy._dollars.domain.order.service;

import com.ssafy._dollars.domain.order.dto.request.OrderApprovalCommand;
import com.ssafy._dollars.domain.order.dto.response.OrderApprovalResponse;
import com.ssafy._dollars.domain.order.entity.ApprovalStatus;
import com.ssafy._dollars.domain.order.entity.OrderApproval;
import com.ssafy._dollars.domain.order.entity.OrderSide;
import com.ssafy._dollars.domain.order.entity.OrderType;
import com.ssafy._dollars.domain.order.entity.TradeEnvironment;
import com.ssafy._dollars.domain.order.repository.OrderApprovalRepository;
import com.ssafy._dollars.domain.order.guard.OrderGuard;
import com.ssafy._dollars.domain.order.guard.OrderGuardProperties;
import com.ssafy._dollars.domain.order.repository.OrderExecutionRepository;
import com.ssafy._dollars.domain.order.repository.OrderRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.dao.DataIntegrityViolationException;

import java.time.Clock;
import java.time.LocalDateTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.math.BigDecimal;
import java.util.List;
import java.util.Map;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.inOrder;

@ExtendWith(MockitoExtension.class)
class OrderApprovalServiceTest {

    private static final Long USER_ID = 1L;
    private static final Long CHAT_ID = 10L;
    private static final Long MESSAGE_ID = 100L;
    private static final String APPROVAL_ID = "ord_abc123";
    private static final Clock FIXED_CLOCK = Clock.fixed(
            OffsetDateTime.of(2026, 9, 20, 11, 0, 0, 0, ZoneOffset.ofHours(9)).toInstant(),
            ZoneId.of("Asia/Seoul")
    );

    @Mock
    OrderApprovalRepository orderApprovalRepository;

    @Mock
    OrderExecutionRepository orderExecutionRepository;

    @Mock
    OrderRepository orderRepository;

    // 관문은 OrderGuardTest 에서 따로 본다. 여기서는 통과시키는 관문을 쓴다.
    private static final OrderGuard PERMISSIVE_GUARD = new OrderGuard(new OrderGuardProperties(true, 0));

    private OrderApprovalService orderApprovalService;

    @BeforeEach
    void setUp() {
        orderApprovalService = new OrderApprovalService(orderApprovalRepository, orderExecutionRepository, orderRepository, PERMISSIVE_GUARD, Clock.systemUTC());
    }

    @Test
    @DisplayName("승인안을 저장하고 같은 대화의 이전 승인안을 사용 불가로 바꾼다")
    void storesApprovalAndSupersedesPreviousOnes() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.empty());
        given(orderApprovalRepository.saveAndFlush(any(OrderApproval.class)))
                .willAnswer(invocation -> stored(invocation.getArgument(0)));

        OrderApprovalResponse response = orderApprovalService.save(USER_ID, CHAT_ID, MESSAGE_ID, command());

        ArgumentCaptor<OrderApproval> saved = ArgumentCaptor.forClass(OrderApproval.class);
        verify(orderApprovalRepository).saveAndFlush(saved.capture());
        assertThat(saved.getValue().getSymbol()).isEqualTo("005930");
        assertThat(saved.getValue().getSide()).isEqualTo(OrderSide.BUY);
        assertThat(saved.getValue().getOrderType()).isEqualTo(OrderType.LIMIT);
        assertThat(saved.getValue().getEnvironment()).isEqualTo(TradeEnvironment.DEMO);
        assertThat(saved.getValue().getWarnings()).containsExactly("모의투자 계좌입니다.");
        assertThat(saved.getValue().getStatus()).isEqualTo(ApprovalStatus.READY);

        verify(orderApprovalRepository).supersedeOthers(
                org.mockito.ArgumentMatchers.eq(CHAT_ID),
                org.mockito.ArgumentMatchers.eq(APPROVAL_ID),
                org.mockito.ArgumentMatchers.eq(ApprovalStatus.SUPERSEDED),
                any(LocalDateTime.class)
        );

        assertThat(response.approvalId()).isEqualTo(APPROVAL_ID);
        assertThat(response.status()).isEqualTo(ApprovalStatus.READY);
        assertThat(response.env()).isEqualTo("demo");
    }

    @Test
    @DisplayName("같은 승인안이 다시 들어오면 먼저 저장된 것을 유지한다")
    void keepsTheFirstApprovalWhenItArrivesTwice() {
        OffsetDateTime expiresAt = OffsetDateTime.of(2026, 9, 20, 11, 33, 0, 0, ZoneOffset.ofHours(9));
        OrderApproval existing = stored(entity(expiresAt));
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(existing));

        OrderApprovalResponse response = orderApprovalService.save(
                USER_ID,
                CHAT_ID,
                MESSAGE_ID,
                command("LIMIT", 72300L, expiresAt.toString())
        );

        assertThat(response.approvalId()).isEqualTo(APPROVAL_ID);
        verify(orderApprovalRepository, never()).saveAndFlush(any(OrderApproval.class));
        verify(orderApprovalRepository, never())
                .supersedeOthers(anyLong(), anyString(), any(ApprovalStatus.class), any(LocalDateTime.class));
    }

    @Test
    void rejectsSameApprovalIdWhenUserProvenanceDiffers() {
        OrderApproval existing = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(existing));

        assertThatThrownBy(() -> orderApprovalService.save(999L, CHAT_ID, MESSAGE_ID, command(
                "LIMIT", 72300L, "2026-09-20T11:33:00+09:00"
        )))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_CONFLICT);
        verify(orderApprovalRepository, never()).saveAndFlush(any(OrderApproval.class));
    }

    @Test
    void rejectsSameApprovalIdWhenImmutablePayloadDiffers() {
        OrderApproval existing = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(existing));

        assertThatThrownBy(() -> orderApprovalService.save(USER_ID, CHAT_ID, MESSAGE_ID,
                new OrderApprovalCommand(
                        APPROVAL_ID, "demo", "005930", "삼성전자", "BUY", 6,
                        "LIMIT", 72300L, 433800L, false, 72300L, null, false,
                        null, null, List.of("모의투자 계좌입니다."),
                        "2026-09-20T11:33:00+09:00"
                )))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_CONFLICT);
        verify(orderApprovalRepository, never()).saveAndFlush(any(OrderApproval.class));
    }

    @Test
    void treatsBigDecimalScaleDifferenceAsTheSameApproval() {
        OffsetDateTime expiresAt = OffsetDateTime.parse("2026-09-20T11:33:00+09:00");
        OrderApproval existing = stored(entity(expiresAt));
        ReflectionTestUtils.setField(existing, "profitLossRate", new BigDecimal("1.00"));
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.of(existing));

        OrderApprovalCommand command = new OrderApprovalCommand(
                APPROVAL_ID, "demo", "005930", "삼성전자", "BUY", 5,
                "LIMIT", 72300L, 361500L, false, 72300L, null, false,
                null, new BigDecimal("1.0"), List.of("모의투자 계좌입니다."),
                expiresAt.toString()
        );

        assertThat(orderApprovalService.save(USER_ID, CHAT_ID, MESSAGE_ID, command).approvalId())
                .isEqualTo(APPROVAL_ID);
        verify(orderApprovalRepository, never()).saveAndFlush(any(OrderApproval.class));
    }

    @Test
    void turnsUniqueInsertRaceIntoApprovalConflictWithoutReload() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.empty());
        given(orderApprovalRepository.saveAndFlush(any(OrderApproval.class)))
                .willThrow(new DataIntegrityViolationException("duplicate"));

        assertThatThrownBy(() -> orderApprovalService.save(USER_ID, CHAT_ID, MESSAGE_ID, command()))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_CONFLICT);
        verify(orderApprovalRepository, times(1)).findByApprovalId(APPROVAL_ID);
    }

    @Test
    void rejectsDifferentPayloadAfterUniqueInsertRace() {
        OffsetDateTime expiresAt = OffsetDateTime.parse("2026-09-20T11:33:00+09:00");
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID))
                .willReturn(Optional.empty());
        given(orderApprovalRepository.saveAndFlush(any(OrderApproval.class)))
                .willThrow(new DataIntegrityViolationException("duplicate"));

        assertThatThrownBy(() -> orderApprovalService.save(USER_ID, CHAT_ID, MESSAGE_ID,
                new OrderApprovalCommand(
                        APPROVAL_ID, "demo", "005930", "삼성전자", "BUY", 6,
                        "LIMIT", 72300L, 433800L, false, 72300L, null, false,
                        null, null, List.of("모의투자 계좌입니다."), expiresAt.toString()
                )))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_CONFLICT);
        verify(orderApprovalRepository, times(1)).findByApprovalId(APPROVAL_ID);
    }

    @Test
    void approvesOwnedReadyApprovalUsingInjectedClock() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        OrderApprovalResponse response = service.approve(USER_ID, APPROVAL_ID);

        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.APPROVED);
        assertThat(response.status()).isEqualTo(ApprovalStatus.APPROVED);
        verify(orderApprovalRepository).findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID);
    }

    @Test
    void calculatesExpiryTimeAfterTheApprovalRowLockLookup() {
        Clock clock = org.mockito.Mockito.mock(Clock.class);
        given(clock.instant()).willReturn(FIXED_CLOCK.instant());
        OrderApprovalService service = new OrderApprovalService(orderApprovalRepository, orderExecutionRepository, orderRepository, PERMISSIVE_GUARD, clock);
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        service.approve(USER_ID, APPROVAL_ID);

        InOrder order = inOrder(orderApprovalRepository, clock);
        order.verify(orderApprovalRepository).findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID);
        order.verify(clock).instant();
    }

    @Test
    void approvedApprovalIsIdempotent() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        approval.approve();
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThat(service.approve(USER_ID, APPROVAL_ID).status()).isEqualTo(ApprovalStatus.APPROVED);
        verify(orderApprovalRepository).findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID);
    }

    @Test
    void rejectsExpiredReadyApproval() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T10:59:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.approve(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_EXPIRED);
        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.READY);
    }

    @Test
    void declinesOwnedReadyApproval() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        OrderApprovalResponse response = service.decline(USER_ID, APPROVAL_ID);

        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.DECLINED);
        assertThat(response.status()).isEqualTo(ApprovalStatus.DECLINED);
    }

    @Test
    void declinedApprovalIsIdempotent() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        approval.decline();
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThat(service.decline(USER_ID, APPROVAL_ID).status()).isEqualTo(ApprovalStatus.DECLINED);
    }

    @Test
    void cannotDeclineAfterApproval() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        approval.approve();
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.decline(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_NOT_DECLINABLE);
        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.APPROVED);
    }

    @Test
    void cannotDeclineExpiredApproval() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T10:59:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.decline(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_EXPIRED);
        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.READY);
    }

    @Test
    void declinedApprovalCannotBeApproved() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        approval.decline();
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.approve(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_NOT_APPROVABLE);
    }

    @Test
    void hidesMissingAndForeignApprovalAsNotFound() {
        OrderApprovalService service = serviceWithFixedClock();
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(anyString(), anyLong()))
                .willReturn(Optional.empty());

        assertThatThrownBy(() -> service.approve(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND);
        assertThatThrownBy(() -> service.approve(999L, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.RESOURCE_NOT_FOUND);
    }

    @Test
    void rejectsNonReadyApproval() {
        OrderApprovalService service = serviceWithFixedClock();
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        ReflectionTestUtils.setField(approval, "status", ApprovalStatus.SUPERSEDED);
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.approve(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_APPROVAL_NOT_APPROVABLE);
    }

    @Test
    @DisplayName("만료 시각이 지났으면 만료 상태로 보여준다")
    void showsExpiredStatusAfterTheDeadline() {
        OrderApproval expired = stored(entity(OffsetDateTime.now(ZoneOffset.UTC).minusMinutes(1)));
        given(orderApprovalRepository.findByMessageIdIn(List.of(MESSAGE_ID))).willReturn(List.of(expired));

        Map<Long, OrderApprovalResponse> found = orderApprovalService.findByMessageIds(List.of(MESSAGE_ID));

        assertThat(found.get(MESSAGE_ID).status()).isEqualTo(ApprovalStatus.EXPIRED);
    }

    @Test
    @DisplayName("지정가인데 가격이 없으면 저장하지 않는다")
    void rejectsLimitOrderWithoutPrice() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> orderApprovalService.save(
                USER_ID,
                CHAT_ID,
                MESSAGE_ID,
                command("LIMIT", null, OffsetDateTime.now(ZoneOffset.UTC).plusMinutes(3).toString())
        ))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);

        verify(orderApprovalRepository, never()).saveAndFlush(any(OrderApproval.class));
    }

    @Test
    @DisplayName("시장가인데 가격이 있으면 저장하지 않는다")
    void rejectsMarketOrderWithPrice() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> orderApprovalService.save(
                USER_ID,
                CHAT_ID,
                MESSAGE_ID,
                command("MARKET", 72300L, OffsetDateTime.now(ZoneOffset.UTC).plusMinutes(3).toString())
        ))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);
    }

    @Test
    @DisplayName("만료 시각 형식이 잘못되면 저장하지 않는다")
    void rejectsBrokenExpiresAt() {
        given(orderApprovalRepository.findByApprovalId(APPROVAL_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> orderApprovalService.save(
                USER_ID,
                CHAT_ID,
                MESSAGE_ID,
                command("LIMIT", 72300L, "2026-09-18 12:00:00")
        ))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.INVALID_INPUT);
    }

    @Test
    @DisplayName("승인안이 없는 메시지는 빈 결과를 돌려준다")
    void returnsEmptyWhenNoApprovalExists() {
        assertThat(orderApprovalService.findByMessageIds(List.of())).isEmpty();
        verify(orderApprovalRepository, never()).findByMessageIdIn(any());
    }

    private OrderApprovalCommand command() {
        return command("LIMIT", 72300L, OffsetDateTime.now(ZoneOffset.UTC).plusMinutes(3).toString());
    }

    private OrderApprovalService serviceWithFixedClock() {
        return new OrderApprovalService(orderApprovalRepository, orderExecutionRepository, orderRepository, PERMISSIVE_GUARD, FIXED_CLOCK);
    }

    private OrderApprovalCommand command(String orderType, Long price, String expiresAt) {
        return new OrderApprovalCommand(
                APPROVAL_ID,
                "demo",
                "005930",
                "삼성전자",
                "BUY",
                5,
                orderType,
                price,
                361500L,
                false,
                72300L,
                null,
                false,
                null,
                null,
                List.of("모의투자 계좌입니다."),
                expiresAt
        );
    }

    @Test
    @DisplayName("한도를 넘는 주문은 승인하지 않고, 승인안을 READY 로 남겨 둔다")
    void doesNotApproveOrderOverTheAmountLimit() {
        OrderApprovalService service = new OrderApprovalService(
                orderApprovalRepository, orderExecutionRepository, orderRepository,
                new OrderGuard(new OrderGuardProperties(true, 100_000L)), FIXED_CLOCK);
        // 예상 금액 361,500 원짜리 승인안이다. 한도 100,000 원을 넘는다.
        OrderApproval approval = stored(entity(OffsetDateTime.parse("2026-09-20T11:33:00+09:00")));
        given(orderApprovalRepository.findOwnedByApprovalIdForUpdate(APPROVAL_ID, USER_ID))
                .willReturn(Optional.of(approval));

        assertThatThrownBy(() -> service.approve(USER_ID, APPROVAL_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ORDER_AMOUNT_LIMIT_EXCEEDED);
        assertThat(approval.getStatus()).isEqualTo(ApprovalStatus.READY);
    }

    private OrderApproval entity(OffsetDateTime expiresAt) {
        return OrderApproval.builder()
                .approvalId(APPROVAL_ID)
                .userId(USER_ID)
                .chatId(CHAT_ID)
                .messageId(MESSAGE_ID)
                .environment(TradeEnvironment.DEMO)
                .symbol("005930")
                .stockName("삼성전자")
                .side(OrderSide.BUY)
                .quantity(5)
                .orderType(OrderType.LIMIT)
                .price(72300L)
                .estimatedAmount(361500L)
                .estimate(false)
                .referencePrice(72300L)
                .warnings(List.of("모의투자 계좌입니다."))
                .expiresAt(expiresAt.withOffsetSameInstant(ZoneOffset.UTC).toLocalDateTime())
                .build();
    }

    private OrderApproval stored(OrderApproval approval) {
        ReflectionTestUtils.setField(approval, "id", 1L);
        return approval;
    }
}
