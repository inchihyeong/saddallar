package com.ssafy._dollars.domain.user.service;

import java.time.Clock;
import java.time.LocalDateTime;

import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import com.ssafy._dollars.domain.account.service.AccountDisconnectService;
import com.ssafy._dollars.domain.auth.repository.RefreshTokenRepository;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.RequiredArgsConstructor;
import lombok.extern.slf4j.Slf4j;

/**
 * 회원 탈퇴 — soft delete.
 *
 * <p>순서가 중요하다. <b>① 증권 계좌 연결 해제 → ② 사용자 행 탈퇴 처리 + 리프레시 토큰 전부 폐기.</b></p>
 *
 * <p>🔒 ①이 먼저인 이유: 계좌 행에 암호화된 앱키·시크릿·계좌번호가 있다. ②가 먼저 되고 ①이
 * 실패하면 "탈퇴한 사용자의 증권 인증정보가 DB 에 남는" 상태가 된다. 반대(①만 되고 ② 실패)는
 * 사용자가 다시 시도하거나 계좌를 다시 연결하면 그만이다. ①은 {@link AccountDisconnectService}
 * 를 그대로 쓴다 — 잠금·Redis 토큰 정리·재시도가 거기 있다. 거기서 나는 예외
 * ({@code SERVICE_UNAVAILABLE}·{@code ACCOUNT_OPERATION_IN_PROGRESS})는 그대로 올라가고
 * 사용자는 탈퇴되지 않은 채 다시 시도할 수 있다.</p>
 *
 * <p>②를 {@link TransactionTemplate} 으로 따로 감싸는 이유: ①이 Redis 를 부르고 자체
 * 트랜잭션·잠금을 가진다. 메서드 전체를 {@code @Transactional} 로 묶으면 그 동안 DB 커넥션을
 * 잡고, ①의 "커밋 후 캐시 정리" 의미도 깨진다.</p>
 *
 * <p>💰 액세스 토큰은 회수할 수 없다(무상태 JWT). 리프레시 토큰을 전부 폐기하므로 이미 발급된
 * 액세스 토큰의 남은 수명(최대 30분) 동안만 요청이 통과하고, 그 사이에도 사용자·계좌를 읽는
 * 서비스는 탈퇴 사용자를 {@code USER_NOT_FOUND}·{@code RESOURCE_NOT_FOUND} 로 거절한다.</p>
 */
@Service
@Slf4j
@RequiredArgsConstructor
public class UserWithdrawalService {

    private final UserRepository userRepository;
    private final RefreshTokenRepository refreshTokenRepository;
    private final AccountDisconnectService accountDisconnectService;
    private final TransactionTemplate transactionTemplate;
    private final Clock clock;

    public void withdraw(Long userId) {
        // 이미 탈퇴한 사용자는 없는 사용자다. 두 번 탈퇴시키지 않고 404.
        userRepository.findById(userId)
                .filter(user -> !user.isDeleted())
                .orElseThrow(() -> new BusinessException(ErrorCode.USER_NOT_FOUND));

        accountDisconnectService.disconnect(userId);

        int revoked = transactionTemplate.execute(status -> {
            // 벌크 update 가 영속성 컨텍스트를 비우므로(clearAutomatically) 엔티티 변경은 그 뒤에 한다.
            // 쿼리 쪽도 flushAutomatically 로 막아 두었지만, 순서까지 맞춰 두 겹으로.
            int count = refreshTokenRepository.revokeAllByUserId(userId, LocalDateTime.now(clock));
            User user = userRepository.findById(userId)
                    .filter(found -> !found.isDeleted())
                    .orElseThrow(() -> new BusinessException(ErrorCode.USER_NOT_FOUND));
            user.withdraw();
            return count;
        });

        log.atInfo()
                .addKeyValue("event", "user_withdrawn")
                .addKeyValue("userId", userId)
                .addKeyValue("refreshTokensRevoked", revoked)
                .log("User withdrawn");
    }
}
