package com.ssafy._dollars.domain.user.dto.request;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;

/**
 * 프로필 수정. 두 필드 모두 선택이고 {@code null} 이면 그 필드는 바꾸지 않는다.
 *
 * <p>길이 상한은 DB 컬럼({@code user_name 50}, {@code profile_img 500})과 같다.
 * 여기서 안 막으면 JPA 가 컬럼 길이 위반으로 500 을 낸다 — 사용자 잘못을 서버 오류로
 * 보여주게 된다.</p>
 *
 * <p>이메일은 받지 않는다. OAuth 제공자 값이라 바꾸면 로그인 매칭이 어긋난다.</p>
 */
public record UserProfileUpdateRequest(
        @Size(min = 1, max = 50, message = "이름은 1~50자여야 합니다.")
        @Pattern(regexp = "^(?!\\s*$).+", message = "이름은 공백만으로 이루어질 수 없습니다.")
        String name,

        @Size(max = 500, message = "프로필 이미지 URL 은 500자 이하여야 합니다.")
        String profileImg
) {

    /**
     * 둘 다 없으면 바꿀 게 없다 — 빈 PATCH 는 실수일 가능성이 높아 거절한다.
     *
     * <p>이름이 {@code isXxx} 인 이유: Bean Validation 은 getter 형태의 메서드만
     * 프로퍼티로 보고 검증한다. {@code hasAnyField()} 로 두면 조용히 무시된다.</p>
     */
    @AssertTrue(message = "수정할 항목이 없습니다.")
    public boolean isAnyFieldPresent() {
        return name != null || profileImg != null;
    }
}
