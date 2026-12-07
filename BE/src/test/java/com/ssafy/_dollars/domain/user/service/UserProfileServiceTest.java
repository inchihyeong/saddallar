package com.ssafy._dollars.domain.user.service;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;

import java.util.Optional;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.test.util.ReflectionTestUtils;

import com.ssafy._dollars.domain.user.dto.request.UserProfileUpdateRequest;
import com.ssafy._dollars.domain.user.entity.Provider;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

@ExtendWith(MockitoExtension.class)
class UserProfileServiceTest {

    private static final Long USER_ID = 42L;

    @Mock
    UserRepository userRepository;

    @InjectMocks
    UserProfileService service;

    @Test
    void returnsActiveUser() {
        User user = user("김투자", "https://img/1.png");
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        assertThat(service.getProfile(USER_ID)).isSameAs(user);
    }

    @Test
    void missingUserIsNotFound() {
        given(userRepository.findById(USER_ID)).willReturn(Optional.empty());

        assertThatThrownBy(() -> service.getProfile(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.USER_NOT_FOUND);
    }

    @Test
    void deletedUserIsTreatedAsNotFound() {
        // 탈퇴 기능은 아직 없지만 컬럼은 있다. 토큰이 살아 있는 동안 탈퇴한 사용자가
        // 프로필을 읽거나 고치는 경로를 지금부터 막는다.
        User deleted = user("탈퇴자", null);
        ReflectionTestUtils.setField(deleted, "deleted", true);
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(deleted));

        assertThatThrownBy(() -> service.getProfile(USER_ID))
                .isInstanceOf(BusinessException.class)
                .extracting(e -> ((BusinessException) e).getErrorCode())
                .isEqualTo(ErrorCode.USER_NOT_FOUND);
        assertThatThrownBy(() -> service.updateProfile(USER_ID, new UserProfileUpdateRequest("x", null)))
                .isInstanceOf(BusinessException.class);
    }

    @Test
    void updatesOnlyProvidedFields() {
        User user = user("김투자", "https://img/old.png");
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        service.updateProfile(USER_ID, new UserProfileUpdateRequest("이투자", null));

        assertThat(user.getName()).isEqualTo("이투자");
        assertThat(user.getProfileImg()).isEqualTo("https://img/old.png");
    }

    @Test
    void stripsWhitespaceAndTreatsBlankAsAbsent() {
        User user = user("김투자", "https://img/old.png");
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        service.updateProfile(USER_ID, new UserProfileUpdateRequest("  박투자  ", "   "));

        assertThat(user.getName()).isEqualTo("박투자");
        assertThat(user.getProfileImg()).isEqualTo("https://img/old.png");
    }

    @Test
    void neverTouchesEmailOrProvider() {
        User user = user("김투자", null);
        given(userRepository.findById(USER_ID)).willReturn(Optional.of(user));

        service.updateProfile(USER_ID, new UserProfileUpdateRequest("이투자", "https://img/new.png"));

        assertThat(user.getEmail()).isEqualTo("user@example.com");
        assertThat(user.getProvider()).isEqualTo(Provider.GOOGLE);
    }

    private static User user(String name, String profileImg) {
        return User.builder()
                .provider(Provider.GOOGLE)
                .providerUserId("g-1")
                .email("user@example.com")
                .name(name)
                .profileImg(profileImg)
                .build();
    }
}
