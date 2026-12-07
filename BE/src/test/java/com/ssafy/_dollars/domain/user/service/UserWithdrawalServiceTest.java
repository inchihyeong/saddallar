package com.ssafy._dollars.domain.user.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.time.LocalDateTime;
import java.util.Optional;

import java.time.Clock;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.auth.repository.RefreshTokenRepository;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class UserWithdrawalServiceTest {

    private static final Long USER_ID = 42L;

    @Mock UserRepository userRepository;
    @Mock RefreshTokenRepository refreshTokenRepository;
    @Mock AccountDisconnectService accountDisconnectService;

    private UserWithdrawalService service;
    private User user;

    @BeforeEach
    void setUp() {
        // 진짜 TransactionTemplate + 가짜 매니저. 콜백이 실제로 실행되는지가 중요하다.
        TransactionTemplate template = new TransactionTemplate(mock(PlatformTransactionManager.class));
        service = new UserWithdrawalService(
                userRepository,
                refreshTokenRepository,
                accountDisconnectService,
                template,
                Clock.systemUTC()
        );
        user = User.builder()
                .provider(Provider.GOOGLE)
                .providerUserId("g-1")
                .email("user@example.com")
                .name("김투자")
                .profileImg("https://img/1.png")
                .build();
    }

    @Test
    void disconnectsAccountBeforeMarkingUserDeletedAndRevokesAllRefreshTokens() {
        // 🔒 순서의 본론. 계좌(암호화된 앱키)가 먼저 지워져야 "탈퇴자의 인증정보가 남는" 상태가 없다.
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));
        given(refreshTokenRepository.revokeAllByUserId(eq(USER_ID), any(LocalDateTime.class))).willReturn(2);

        service.withdraw(USER_ID);

        InOrder order = inOrder(accountDisconnectService, refreshTokenRepository);
        order.verify(accountDisconnectService).disconnect(USER_ID);
        order.verify(refreshTokenRepository).revokeAllByUserId(eq(USER_ID), any(LocalDateTime.class));
        assertThat(user.isDeleted()).isTrue();
    }

    @Test
    void withdrawalErasesPersonalDataButKeepsOauthIdentity() {
        // 🔒 행은 남지만 개인정보는 남지 않는다. provider 식별자는 재로그인 매칭용으로 남긴다.
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        service.withdraw(USER_ID);

        assertThat(user.getEmail()).isNull();
        assertThat(user.getProfileImg()).isNull();
        assertThat(user.getName()).isEqualTo(User.WITHDRAWN_NAME);
        assertThat(user.getProvider()).isEqualTo(Provider.GOOGLE);
        assertThat(user.getProviderUserId()).isEqualTo("g-1");
    }

    @Test
    void accountDisconnectFailureLeavesUserActive() {
        // 계좌 해제가 실패하면(잠금 경합·Redis 장애) 탈퇴도 안 된다. 사용자가 다시 시도한다.
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));
        given(accountDisconnectService.disconnect(USER_ID))
                .willThrow(new BusinessException(ErrorCode.ACCOUNT_OPERATION_IN_PROGRESS));

        assertThatThrownBy(() -> service.withdraw(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.ACCOUNT_OPERATION_IN_PROGRESS);

        assertThat(user.isDeleted()).isFalse();
        assertThat(user.getEmail()).isEqualTo("user@example.com");
        verify(refreshTokenRepository, never()).revokeAllByUserId(any(), any());
    }

    @Test
    void alreadyDeletedUserIsNotFoundAndNothingElseRuns() {
        ReflectionTestUtils.setField(user, "deleted", true);
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        assertThatThrownBy(() -> service.withdraw(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.USER_NOT_FOUND);
        verifyNoInteractions(accountDisconnectService, refreshTokenRepository);
    }

    @Test
    void missingUserIsNotFound() {
        given(userRepository.findById(USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service.withdraw(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.USER_NOT_FOUND);
        verifyNoInteractions(accountDisconnectService, refreshTokenRepository);
    }
}
