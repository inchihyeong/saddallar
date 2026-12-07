package com.ssafy._dollars.domain.account.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;

import com.ssafy._dollars.domain.account.dto.request.AccountConnectRequest;
import com.ssafy._dollars.domain.account.dto.response.AccountBalanceResponse;
import com.ssafy._dollars.domain.account.dto.response.AccountInfoResponse;
import com.ssafy._dollars.domain.account.dto.response.AccountConnectResponse;
import com.ssafy._dollars.domain.account.service.AccountBalanceService;
import com.ssafy._dollars.domain.account.service.AccountConnectionCommand;
import com.ssafy._dollars.domain.account.service.AccountConnectionRequestMapper;
import com.ssafy._dollars.domain.account.service.AccountConnectionResult;
import com.ssafy._dollars.domain.account.service.AccountConnectionService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.response.ErrorCode;
import com.ssafy._dollars.domain.account.service.AccountDisconnectResult;
import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.account.service.AccountQueryService;
import com.ssafy._dollars.domain.account.service.ConnectedAccountInfo;
import com.ssafy._dollars.domain.account.resilience.RedisTokenCacheCleanupExecutionResult;
import com.ssafy._dollars.domain.investment_bank.client.KisBalanceSnapshot;

@ExtendWith(MockitoExtension.class)
class AccountControllerTest {

    private static final Long USER_ID = 42L;

    @Mock
    AccountConnectionService accountConnectionService;

    @Mock
    AccountConnectionRequestMapper requestMapper;

    @Mock
    AccountDisconnectService accountDisconnectService;

    @Mock
    AccountQueryService accountQueryService;

    @Mock
    AccountBalanceService accountBalanceService;

    @Test
    void createsAccountWith201AndAuthenticatedPrincipalUserId() {
        AccountController controller = controller();
        AccountConnectRequest request = validRequest();
        AccountConnectionCommand command = new AccountConnectionCommand(
                USER_ID, 1, "real", "01", "APP", "SECRET", "12345678"
        );
        given(requestMapper.toCommand(eq(USER_ID), any(AccountConnectRequest.class)))
                .willReturn(command);
        given(accountConnectionService.connect(command))
                .willReturn(new AccountConnectionResult(10, 1, "real"));

        ResponseEntity<ApiResponse<AccountConnectResponse>> response =
                controller.connect(principalAuthentication(USER_ID), request);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.CREATED);
        assertThat(response.getBody().success()).isTrue();
        assertThat(response.getBody().data().accountId()).isEqualTo(10);
        assertThat(response.getBody().data().ibId()).isEqualTo(1);
        assertThat(response.getBody().data().tradingEnvironment()).isEqualTo("real");
        verify(requestMapper).toCommand(eq(USER_ID), eq(request));
        verify(accountConnectionService).connect(command);
    }

    @Test
    void propagatesBusinessExceptionToGlobalExceptionHandler() {
        AccountController controller = controller();
        AccountConnectionCommand command = new AccountConnectionCommand(
                USER_ID, 1, "real", "01", "APP", "SECRET", "12345678"
        );
        given(requestMapper.toCommand(eq(USER_ID), any(AccountConnectRequest.class)))
                .willReturn(command);
        given(accountConnectionService.connect(command))
                .willThrow(new BusinessException(ErrorCode.ACCOUNT_ALREADY_CONNECTED));

        assertThatThrownBy(() -> controller.connect(principalAuthentication(USER_ID), validRequest()))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.ACCOUNT_ALREADY_CONNECTED);
    }

    @Test
    void rejectsUnexpectedAuthenticationPrincipal() {
        AccountController controller = controller();
        UsernamePasswordAuthenticationToken authentication =
                new UsernamePasswordAuthenticationToken("42", null, List.of());

        assertThatThrownBy(() -> controller.connect(authentication, validRequest()))
                .isInstanceOf(BusinessException.class)
                .extracting(exception -> ((BusinessException) exception).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
    }

    @Test
    void disconnectsWithAuthenticatedPrincipalAndReturns204WithoutBody() {
        AccountController controller = controller();
        given(accountDisconnectService.disconnect(USER_ID))
                .willReturn(AccountDisconnectResult.alreadyDisconnected());

        ResponseEntity<Void> response = controller.disconnect(principalAuthentication(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.NO_CONTENT);
        assertThat(response.getBody()).isNull();
        verify(accountDisconnectService).disconnect(USER_ID);
    }

    @Test
    void disconnectKeeps204WhenRedisCleanupIsDegraded() {
        AccountController controller = controller();
        given(accountDisconnectService.disconnect(USER_ID))
                .willReturn(AccountDisconnectResult.disconnected(
                        RedisTokenCacheCleanupExecutionResult.RETRY_EXHAUSTED));

        ResponseEntity<Void> response = controller.disconnect(principalAuthentication(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.NO_CONTENT);
        assertThat(response.getBody()).isNull();
    }

    @Test
    void disconnectRejectsUnexpectedAuthenticationPrincipal() {
        AccountController controller = controller();
        UsernamePasswordAuthenticationToken authentication =
                new UsernamePasswordAuthenticationToken("42", null, List.of());

        assertThatThrownBy(() -> controller.disconnect(authentication))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.UNAUTHORIZED));
        verifyNoInteractions(accountDisconnectService);
    }

    @Test
    void getsConnectedAccountMetadataWithAuthenticatedPrincipal() {
        AccountController controller = controller();
        given(accountQueryService.getConnectedAccount(USER_ID))
                .willReturn(new ConnectedAccountInfo(
                        100, 1, "한국투자증권", "KIS", "real", "****5678-01"
                ));

        ResponseEntity<ApiResponse<AccountInfoResponse>> response =
                controller.getConnectedAccount(principalAuthentication(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        assertThat(response.getBody().success()).isTrue();
        assertThat(response.getBody().data().accountId()).isEqualTo(100);
        assertThat(response.getBody().data().ibId()).isEqualTo(1);
        assertThat(response.getBody().data().ibName()).isEqualTo("한국투자증권");
        assertThat(response.getBody().data().ibCode()).isEqualTo("KIS");
        assertThat(response.getBody().data().tradingEnvironment()).isEqualTo("real");
        assertThat(response.getBody().data().maskedAccountNumber()).isEqualTo("****5678-01");
        verify(accountQueryService).getConnectedAccount(USER_ID);
    }

    @Test
    void rejectsUnexpectedAuthenticationPrincipalForAccountQuery() {
        AccountController controller = controller();
        UsernamePasswordAuthenticationToken authentication =
                new UsernamePasswordAuthenticationToken("42", null, List.of());

        assertThatThrownBy(() -> controller.getConnectedAccount(authentication))
                .isInstanceOfSatisfying(BusinessException.class, exception ->
                        assertThat(exception.getErrorCode()).isEqualTo(ErrorCode.UNAUTHORIZED));
        verifyNoInteractions(accountQueryService);
    }

    @Test
    void returnsBalanceForAuthenticatedPrincipal() {
        AccountController controller = controller();
        KisBalanceSnapshot snapshot = new KisBalanceSnapshot(
                29_390L, 29_390L, 29_390L, 29_995L, 609L, -4L, 29_995L,
                List.of(new KisBalanceSnapshot.Holding(
                        "058820", "CMG제약", 1L, 1L, 609L, 605L, 609L, 605L, -4L, -0.65)));
        given(accountBalanceService.getBalance(USER_ID)).willReturn(snapshot);

        ResponseEntity<ApiResponse<AccountBalanceResponse>> response =
                controller.getBalance(principalAuthentication(USER_ID));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.OK);
        AccountBalanceResponse body = response.getBody().data();
        assertThat(body.summary().cash()).isEqualTo(29_390L);
        assertThat(body.summary().totalQty()).isEqualTo(1L);
        assertThat(body.positions()).hasSize(1);
        assertThat(body.positions().get(0).symbol()).isEqualTo("058820");
        verify(accountBalanceService).getBalance(USER_ID);
    }

    @Test
    void balanceRejectsMissingAuthenticationBeforeCallingService() {
        assertThatThrownBy(() -> controller().getBalance(null))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.UNAUTHORIZED);
        verifyNoInteractions(accountBalanceService);
    }

    private AccountController controller() {
        return new AccountController(
                accountConnectionService,
                accountDisconnectService,
                accountQueryService,
                accountBalanceService,
                requestMapper
        );
    }

    private static AccountConnectRequest validRequest() {
        return new AccountConnectRequest(
                1, "real", "12345678-01", "APP", "SECRET"
        );
    }

    private static UsernamePasswordAuthenticationToken principalAuthentication(Long userId) {
        return new UsernamePasswordAuthenticationToken(
                userId,
                null,
                List.of(new SimpleGrantedAuthority("ROLE_USER"))
        );
    }
}
