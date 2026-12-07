package com.ssafy._dollars.domain.chat.controller;

import com.ssafy._dollars.domain.chat.dto.request.ChatCreate;
import com.ssafy._dollars.domain.chat.dto.request.ChatListRequest;
import com.ssafy._dollars.domain.chat.dto.request.ChatTitleUpdate;
import com.ssafy._dollars.domain.chat.dto.response.ChatPageResponse;
import com.ssafy._dollars.domain.chat.dto.response.ChatResponse;
import com.ssafy._dollars.domain.chat.service.ChatDeletionFacade;
import com.ssafy._dollars.domain.chat.service.ChatService;
import com.ssafy._dollars.global.response.ApiResponse;
import com.ssafy._dollars.global.security.AuthenticatedUser;
import jakarta.validation.Valid;
import lombok.RequiredArgsConstructor;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.security.core.Authentication;
import org.springframework.web.bind.annotation.DeleteMapping;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.ModelAttribute;
import org.springframework.web.bind.annotation.PatchMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
@RequiredArgsConstructor
@RequestMapping(value = "/api/v1/chats", produces = MediaType.APPLICATION_JSON_VALUE)
public class ChatController {

    private final ChatService chatService;
    private final ChatDeletionFacade chatDeletionFacade;

    @PostMapping
    public ResponseEntity<ApiResponse<ChatResponse>> create(
            @RequestBody @Valid ChatCreate request,
            Authentication authentication
    ) {
        Long userId = Long.parseLong(authentication.getName());
        ChatResponse response = chatService.create(userId, request.message());

        return ResponseEntity.status(HttpStatus.CREATED)
                .body(ApiResponse.ok(response));
    }

    @GetMapping
    public ResponseEntity<ApiResponse<ChatPageResponse>> getChats(
            @Valid @ModelAttribute ChatListRequest request,
            Authentication authentication
    ) {
        Long userId = Long.parseLong(authentication.getName());
        ChatPageResponse response = chatService.getChats(
                userId,
                request.cursor(),
                request.sizeOrDefault()
        );

        return ResponseEntity.ok(ApiResponse.ok(response));
    }

    @PatchMapping("/{chatId}")
    public ResponseEntity<ApiResponse<ChatResponse>> updateTitle(
            @PathVariable Long chatId,
            @RequestBody @Valid ChatTitleUpdate request,
            Authentication authentication
    ) {
        Long userId = AuthenticatedUser.id(authentication);
        ChatResponse response = chatService.updateTitle(userId, chatId, request.chatTitle());

        return ResponseEntity.ok(ApiResponse.ok(response));
    }

    @DeleteMapping("/{chatId}")
    public ResponseEntity<Void> delete(
            @PathVariable Long chatId,
            Authentication authentication
    ) {
        Long userId = Long.parseLong(authentication.getName());
        chatDeletionFacade.delete(userId, chatId);

        return ResponseEntity.noContent().build();
    }
}
