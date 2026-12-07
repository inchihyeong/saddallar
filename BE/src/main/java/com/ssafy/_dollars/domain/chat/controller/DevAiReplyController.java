package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.chat.dto.request.AiReplyCreate;
import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.service.AiReplyService;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.security.AuthenticatedUser;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.context.annotation.Profile;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@Profile("local")
@RestController
@RequiredArgsConstructor
@RequestMapping(value = "/api/v1/dev/ai-reply", produces = MediaType.APPLICATION_JSON_VALUE)
public class DevAiReplyController {

    private final AiReplyService aiReplyService;

    @PostMapping
    public ResponseEntity<ApiResponse<MessageResponse>> send(
            @RequestBody @Valid AiReplyCreate request,
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        MessageResponse response = aiReplyService.handleReply(
                userId,
                request.chatId(),
                request.threadId(),
                request.content(),
                request.approval()
        );

        return ResponseEntity.status(HttpStatus.ACCEPTED).body(ApiResponse.ok(response));
    }
}
