package com.ssafy._dollars.domain.auth.service;

import com.ssafy._dollars.domain.account.service.AccountService;
import com.ssafy._dollars.domain.auth.client.GoogleOAuthClient;
import com.ssafy._dollars.domain.auth.dto.response.GoogleTokenResponse;
import com.ssafy._dollars.domain.auth.dto.response.GoogleUserInfo;
import com.ssafy._dollars.domain.auth.dto.response.LoginResult;
import com.ssafy._dollars.domain.auth.dto.response.RefreshResult;
import com.ssafy._dollars.domain.auth.entity.RefreshToken;
import com.ssafy._dollars.domain.auth.jwt.JwtProvider;
import com.ssafy._dollars.domain.auth.repository.RefreshTokenRepository;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import io.jsonwebtoken.Claims;
import jakarta.transaction.Transactional;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Clock;
import java.time.Duration;
import java.time.LocalDateTime;
import java.util.HexFormat;
import java.util.Optional;

@Service
@RequiredArgsConstructor
public class AuthService {

    private final GoogleOAuthClient googleOAuthClient;
    private final UserRepository userRepository;
    private final RefreshTokenRepository refreshTokenRepository;
    private final JwtProvider jwtProvider;
    private final Clock clock;
    private final AccountService accountService;

    @Transactional
    public LoginResult loginWithGoogle(String code) {
        GoogleTokenResponse token = googleOAuthClient.getAccessToken(code);
        GoogleUserInfo info = googleOAuthClient.getUserInfo(token.accessToken());

        User user = userRepository.findByProviderAndProviderUserId(Provider.GOOGLE, info.sub())
                .orElse(null);
        if (user != null && user.isDeleted()) {
            // 탈퇴 후 같은 구글 계정으로 다시 왔다. UNIQUE(provider, provider_user_id) 라 새 행을
            // 만들 수 없고, 탈퇴 때 지운 개인정보를 구글이 지금 준 값으로 다시 채운다.
            user.reactivate(resolveName(info), info.email(), info.picture());
        }
        if (user == null) {
            user = userRepository.save(
                    User.builder()
                            .name(resolveName(info))
                            .email(info.email())
                            .provider(Provider.GOOGLE)
                            .providerUserId(info.sub())
                            .profileImg(info.picture())
                            .build()
            );
        }

        boolean accountConnected = accountService.isConnected(user.getId());
        String accessToken = jwtProvider.createAccessToken(user.getId(), user.getRole());
        String refreshToken = issueRefreshToken(user.getId());

        return new LoginResult(accessToken, refreshToken, user, accountConnected);
    }

    @Transactional
    public RefreshResult refresh(String refreshToken) {
        if (refreshToken == null || refreshToken.isBlank() || !jwtProvider.validRefresh(refreshToken)) {
            throw unauthorized("유효하지 않은 리프레시 토큰입니다.");
        }

        Claims claims = jwtProvider.parse(refreshToken);
        Long userId = jwtProvider.getUserId(claims);
        String tokenHash = hash(refreshToken);

        RefreshToken storedToken = refreshTokenRepository.findByTokenHashForUpdate(tokenHash)
                .orElseThrow(() -> unauthorized("서버에 등록되지 않은 리프레시 토큰입니다."));

        LocalDateTime now = LocalDateTime.now(clock);
        if (!storedToken.getUserId().equals(userId)
                || storedToken.isRevoked()
                || storedToken.isExpired(now)) {
            throw unauthorized("만료되었거나 폐기된 리프레시 토큰입니다.");
        }

        User user = userRepository.findById(userId)
                .filter(found -> !found.isDeleted())
                .orElseThrow(() -> unauthorized("사용자를 찾을 수 없습니다."));

        storedToken.revoke(now);

        String newAccessToken = jwtProvider.createAccessToken(user.getId(), user.getRole());
        String newRefreshToken = issueRefreshToken(user.getId());

        return new RefreshResult(newAccessToken, newRefreshToken);
    }

    @Transactional
    public Optional<Long> logout(String refreshToken) {
        if (refreshToken == null || refreshToken.isBlank()) {
            return Optional.empty();
        }
        Optional<RefreshToken> found = refreshTokenRepository.findByTokenHash(hash(refreshToken));
        if(found.isPresent()){
            RefreshToken token = found.get();
            token.revoke(LocalDateTime.now(clock));
            return Optional.of(token.getUserId());
        }
        return Optional.empty();
    }

    private String issueRefreshToken(Long userId) {
        String refreshToken = jwtProvider.createRefreshToken(userId);
        refreshTokenRepository.save(
                RefreshToken.builder()
                        .userId(userId)
                        .tokenHash(hash(refreshToken))
                        .expiresAt(LocalDateTime.now(clock).plus(Duration.ofMillis(jwtProvider.getRefreshExpMs())))
                        .build()
        );
        return refreshToken;
    }

    private String hash(String token) {
        try {
            MessageDigest digest = MessageDigest.getInstance("SHA-256");
            byte[] hashed = digest.digest(token.getBytes(StandardCharsets.UTF_8));
            return HexFormat.of().formatHex(hashed);
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 알고리즘을 사용할 수 없습니다.", e);
        }
    }

    private ResponseStatusException unauthorized(String message) {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, message);
    }

    private String resolveName(GoogleUserInfo info) {
        if (info.name() != null && !info.name().isBlank()) return info.name();
        if (info.email() != null) return info.email().split("@")[0];
        return "사용자";
    }

}
