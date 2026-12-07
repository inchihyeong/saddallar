package com.ssafy._dollars.domain.chat.repository;

import java.util.Optional;
import java.util.UUID;

import com.ssafy._dollars.domain.chat.entity.AiJobEvent;

import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

@Repository
public interface AiJobEventRepository extends JpaRepository<AiJobEvent, Long> {

    boolean existsByEventId(UUID eventId);

    Optional<AiJobEvent> findByEventId(UUID eventId);
}
