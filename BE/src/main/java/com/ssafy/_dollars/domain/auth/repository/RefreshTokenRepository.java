package com.ssafy._dollars.domain.auth.repository;

import com.ssafy._dollars.domain.auth.entity.RefreshToken;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;

import java.time.LocalDateTime;
import java.util.Optional;

public interface RefreshTokenRepository extends JpaRepository<RefreshToken, Long> {

    Optional<RefreshToken> findByTokenHash(String tokenHash);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select rt from RefreshToken rt where rt.tokenHash = :tokenHash")
    Optional<RefreshToken> findByTokenHashForUpdate(@Param("tokenHash") String tokenHash);

    /**
     * 사용자의 살아 있는 리프레시 토큰을 전부 폐기한다. 탈퇴 시 쓴다.
     *
     * <p>💰 {@code flushAutomatically} 가 없으면 같은 트랜잭션에서 먼저 바꿔 둔 <b>다른</b> 엔티티의
     * 변경이 사라진다. Hibernate 는 JPQL 벌크 update 앞에서 그 update 가 건드리는 테이블의
     * 더티 엔티티만 flush 한다 — {@code users} 를 고친 뒤 이 쿼리를 부르면 flush 없이
     * {@code clearAutomatically} 가 영속성 컨텍스트를 비워 {@code is_deleted} 변경이 증발한다.
     * 로컬 E2E 에서 실제로 그렇게 됐다 (2026-09-17).</p>
     *
     * @return 폐기된 건수
     */
    @Modifying(flushAutomatically = true, clearAutomatically = true)
    @Query("update RefreshToken rt set rt.revokedAt = :now where rt.userId = :userId and rt.revokedAt is null")
    int revokeAllByUserId(@Param("userId") Long userId, @Param("now") LocalDateTime now);
}
