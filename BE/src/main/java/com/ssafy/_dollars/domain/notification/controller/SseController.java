package com.ssafy._dollars.domain.notification.controller;

import com.ssafy._dollars.domain.notification.service.SseEmitterRegistry;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.servlet.mvc.method.annotation.SseEmitter;

@RestController
@RequiredArgsConstructor
@RequestMapping("/api/v1/sse")
public class SseController {

    private static final String ACCEL_BUFFERING_HEADER = "X-Accel-Buffering";

    private final SseEmitterRegistry sseEmitterRegistry;

    @GetMapping(value = "/subscribe", produces = MediaType.TEXT_EVENT_STREAM_VALUE)
    public ResponseEntity<SseEmitter> subscribe(Authentication authentication) {
        // SSE has no replay buffer. After reconnect, clients should fetch each active
        // order snapshot; a non-null chatId means the related chat messages can be
        // invalidated/refetched as well.
        Long userId = Long.parseLong(authentication.getName());
        SseEmitter emitter = sseEmitterRegistry.subscribe(userId);

        return ResponseEntity.ok()
                .cacheControl(CacheControl.noCache())
                .header(ACCEL_BUFFERING_HEADER, "no")
                .body(emitter);
    }
}
