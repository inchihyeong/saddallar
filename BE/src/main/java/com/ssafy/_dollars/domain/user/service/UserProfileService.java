package com.ssafy._dollars.domain.user.service;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import com.ssafy._dollars.domain.user.dto.request.UserProfileUpdateRequest;
import com.ssafy._dollars.domain.user.entity.User;
import com.ssafy._dollars.domain.user.repository.UserRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;

import lombok.RequiredArgsConstructor;

@Service
@RequiredArgsConstructor
public class UserProfileService {

    private final UserRepository userRepository;

    @Transactional(readOnly = true)
    public User getProfile(Long userId) {
        return activeUser(userId);
    }

    @Transactional
    public User updateProfile(Long userId, UserProfileUpdateRequest request) {
        User user = activeUser(userId);
        user.updateProfile(trimOrNull(request.name()), trimOrNull(request.profileImg()));
        return user;
    }

    /**
     * 탈퇴({@code is_deleted}) 사용자는 없는 사용자로 본다.
     *
     * <p>탈퇴 기능은 아직 없지만 컬럼은 있다. 지금부터 존중해야 탈퇴를 붙일 때
     * "토큰이 살아 있는 동안 탈퇴한 사용자가 프로필을 고치는" 구멍이 생기지 않는다.</p>
     */
    private User activeUser(Long userId) {
        return userRepository.findById(userId)
                .filter(user -> !user.isDeleted())
                .orElseThrow(() -> new BusinessException(ErrorCode.USER_NOT_FOUND));
    }

    private static String trimOrNull(String value) {
        if (value == null) {
            return null;
        }
        String trimmed = value.strip();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
