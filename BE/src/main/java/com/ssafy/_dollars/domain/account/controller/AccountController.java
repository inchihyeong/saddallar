package com.ssafy._dollars.domain.account.controller;

import jakarta.validation.Valid;

import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.security.core.Authentication;

import com.ssafy._dollars.domain.account.dto.request.AccountConnectRequest;
import com.ssafy._dollars.domain.account.dto.response.AccountBalanceResponse;
import com.ssafy._dollars.domain.account.dto.response.AccountInfoResponse;
import com.ssafy._dollars.domain.account.dto.response.AccountConnectResponse;
import com.ssafy._dollars.domain.account.service.AccountBalanceService;
import com.ssafy._dollars.domain.account.service.AccountConnectionCommand;
import com.ssafy._dollars.domain.account.service.AccountConnectionRequestMapper;
import com.ssafy._dollars.domain.account.service.AccountConnectionResult;
import com.ssafy._dollars.domain.account.service.AccountConnectionService;
import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.account.service.AccountQueryService;
import com.ssafy._dollars.domain.account.service.ConnectedAccountInfo;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.security.AuthenticatedUser;

import lombok.RequiredArgsConstructor;

@RestController
@RequiredArgsConstructor
@RequestMapping("/api/v1/accounts")
public class AccountController {

    private final AccountConnectionService accountConnectionService;
    private final AccountDisconnectService accountDisconnectService;
    private final AccountQueryService accountQueryService;
    private final AccountBalanceService accountBalanceService;
    private final AccountConnectionRequestMapper requestMapper;

    @PostMapping
    public ResponseEntity<ApiResponse<AccountConnectResponse>> connect(
            Authentication authentication,
            @Valid @RequestBody AccountConnectRequest request
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        AccountConnectionCommand command = requestMapper.toCommand(userId, request);
        AccountConnectionResult result = accountConnectionService.connect(command);

        return ResponseEntity.status(HttpStatus.CREATED)
                .body(ApiResponse.ok(AccountConnectResponse.from(result)));
    }

    @GetMapping
    public ResponseEntity<ApiResponse<AccountInfoResponse>> getConnectedAccount(
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        ConnectedAccountInfo result = accountQueryService.getConnectedAccount(userId);

        return ResponseEntity.ok(ApiResponse.ok(AccountInfoResponse.from(result)));
    }

    /**
     * 잔고·보유 종목. KIS 를 실시간으로 부른다 — 응답이 수백 ms 걸리고 장외에도 조회된다.
     * 계좌가 없으면 404, 토큰 발급 제한·KIS 장애는 각각 429·502 다.
     */
    @GetMapping("/balance")
    public ResponseEntity<ApiResponse<AccountBalanceResponse>> getBalance(Authentication authentication) {
        Long userId = AuthenticatedUser.id(authentication);
        return ResponseEntity.ok(ApiResponse.ok(
                AccountBalanceResponse.from(accountBalanceService.getBalance(userId))));
    }

    @DeleteMapping
    public ResponseEntity<Void> disconnect(Authentication authentication) {
        Long userId = AuthenticatedUser.id(authentication);
        accountDisconnectService.disconnect(userId);
        return ResponseEntity.noContent().build();
    }

}
