package com.ssafy._dollars.domain.notification.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.verify;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.http.ResponseEntity;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;

@ExtendWith(MockitoExtension.class)
class SseControllerTest {

    @Mock
    SseEmitterRegistry sseEmitterRegistry;

    @Mock
    SseEmitter emitter;

    @Test
    void opensAuthenticatedSseSubscriptionWithStreamingHeaders() {
        given(sseEmitterRegistry.subscribe(42L)).willReturn(emitter);

        ResponseEntity<SseEmitter> response = controller().subscribe(
                new UsernamePasswordAuthenticationToken("42", null, List.of())
        );

        assertThat(response.getStatusCode().value()).isEqualTo(200);
        assertThat(response.getHeaders().getCacheControl()).contains("no-cache");
        assertThat(response.getHeaders().getFirst("X-Accel-Buffering")).isEqualTo("no");
        assertThat(response.getBody()).isSameAs(emitter);
        verify(sseEmitterRegistry).subscribe(42L);
    }

    private SseController controller() {
        return new SseController(sseEmitterRegistry);
    }
}
