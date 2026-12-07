package com.ssafy._dollars.domain.chat.dto.response;

import java.util.List;

public record ChatPageResponse(List<ChatResponse> chats, Long nextCursor, boolean hasNext) {
}
