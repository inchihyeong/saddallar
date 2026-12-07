package com.ssafy._dollars.domain.user.entity;

import com.ssafy._dollars.global.entity.BaseTimeEntity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.EnumType;
import jakarta.persistence.Enumerated;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "users")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class User extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "user_id")
    private Long id;

    @Enumerated(EnumType.STRING)
    @Column(name = "provider", nullable = false, length = 20)
    private Provider provider;

    @Column(name = "provider_user_id", nullable = false, length = 255)
    private String providerUserId;

    @Column(name = "user_email", length = 255)
    private String email;

    @Column(name = "user_name", nullable = false, length = 50)
    private String name;

    @Column(name = "profile_img", length = 500)
    private String profileImg;

    @Enumerated(EnumType.STRING)
    @Column(name = "role", nullable = false, length = 10)
    private Role role;

    @Column(name = "is_deleted", nullable = false)
    private boolean deleted;

    @Builder
    private User(Provider provider, String providerUserId, String email, String name, String profileImg, Role role) {
        this.provider = provider;
        this.providerUserId = providerUserId;
        this.email = email;
        this.name = name;
        this.profileImg = profileImg;
        this.role = role != null ? role : Role.USER;
        this.deleted = false;
    }

    /**
     * 프로필을 수정한다. {@code null} 인 필드는 건드리지 않는다 — PATCH 의미다.
     *
     * <p>이메일·provider 는 여기 없다. OAuth 제공자가 준 값이라 우리가 바꾸면
     * 다음 로그인 때 사용자 매칭이 어긋난다.</p>
     */
    public void updateProfile(String name, String profileImg) {
        if (name != null) {
            this.name = name;
        }
        if (profileImg != null) {
            this.profileImg = profileImg;
        }
    }

    /** {@link #withdraw()} 가 이름에 남기는 값. 개인정보가 아니라 상태 표시다. */
    public static final String WITHDRAWN_NAME = "탈퇴한 사용자";

    /**
     * 탈퇴 — soft delete. 행은 남기고 개인정보만 지운다.
     *
     * <p>🔒 이메일·이름·프로필 사진은 지운다. 행을 남기는 건 재로그인 매칭과 FK 때문이지
     * 개인정보를 보관하려는 게 아니다. {@code provider}·{@code providerUserId} 는 남긴다 —
     * {@code UNIQUE (provider, provider_user_id)} 라 같은 구글 계정으로 다시 오면 새 행을
     * 만들 수 없고 이 행을 되살려야 한다({@link #reactivate}).</p>
     */
    public void withdraw() {
        this.deleted = true;
        this.email = null;
        this.profileImg = null;
        this.name = WITHDRAWN_NAME;
    }

    /**
     * 탈퇴한 사용자가 같은 OAuth 계정으로 다시 로그인했다. 지웠던 개인정보를 제공자가
     * 지금 준 값으로 다시 채운다. {@code role} 은 유지한다.
     */
    public void reactivate(String name, String email, String profileImg) {
        this.deleted = false;
        this.name = name;
        this.email = email;
        this.profileImg = profileImg;
    }
}
