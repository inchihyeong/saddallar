package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;

import java.time.LocalDateTime;
import java.util.List;

public interface OutboxEventClaimRepository {

    List<OutboxEvent> findClaimableForUpdate(
            LocalDateTime now,
            int batchSize
    );
}
