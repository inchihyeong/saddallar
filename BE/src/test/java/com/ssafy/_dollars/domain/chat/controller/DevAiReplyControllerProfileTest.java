package com.ssafy._dollars.domain.chat.controller;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.ApplicationContext;
import org.springframework.test.context.ActiveProfiles;

import static org.assertj.core.api.Assertions.assertThat;

@SpringBootTest
@ActiveProfiles("test")
class DevAiReplyControllerProfileTest {

    @Autowired
    private ApplicationContext context;

    @Test
    @DisplayName("개발용 답변 진입점은 local 프로필이 아니면 등록되지 않는다")
    void notRegisteredOutsideLocalProfile() {
        assertThat(context.getBeanNamesForType(DevAiReplyController.class)).isEmpty();
    }
}
