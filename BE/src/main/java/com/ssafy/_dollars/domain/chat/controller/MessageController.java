package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.chat.dto.request.MessageCreate;
import com.ssafy._dollars.domain.chat.dto.request.MessageListRequest;
import com.ssafy._dollars.domain.chat.dto.response.MessagePageResponse;
import com.ssafy._dollars.domain.chat.dto.response.MessageResponse;
import com.ssafy._dollars.domain.chat.cancellation.AiJobCancellationFacade;
import com.ssafy._dollars.domain.chat.service.MessageService;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.security.AuthenticatedUser;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequiredArgsConstructor
@RequestMapping(value = "/api/v1/chats/{chatId}/messages", produces = MediaType.APPLICATION_JSON_VALUE)
public class MessageController {

    private final MessageService messageService;
    private final AiJobCancellationFacade cancellationFacade;

    @PostMapping
    public ResponseEntity<ApiResponse<MessageResponse>> send(
            @PathVariable Long chatId,
            @RequestBody @Valid MessageCreate request,
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        MessageResponse response = messageService.send(userId, chatId, request.content());

        return ResponseEntity.status(HttpStatus.ACCEPTED)
                .body(ApiResponse.ok(response));
    }

    @GetMapping
    public ResponseEntity<ApiResponse<MessagePageResponse>> getMessages(
            @PathVariable Long chatId,
            @Valid @ModelAttribute MessageListRequest request,
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        MessagePageResponse response = messageService.getMessages(
                userId,
                chatId,
                request.cursor(),
                request.sizeOrDefault()
        );

        return ResponseEntity.ok(ApiResponse.ok(response));
    }

    @PostMapping("/{userMessageId}/cancel")
    public ResponseEntity<Void> cancel(
            @PathVariable Long chatId,
            @PathVariable Long userMessageId,
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        cancellationFacade.cancelByUser(userId, chatId, userMessageId);

        return ResponseEntity.noContent().build();
    }
}
