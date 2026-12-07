package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.OutboxEvent;

import java.util.Optional;

import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import jakarta.persistence.LockModeType;

@Repository
public interface OutboxEventRepository
        extends JpaRepository<OutboxEvent, Long>, OutboxEventClaimRepository {

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select o from OutboxEvent o where o.outboxId = :outboxId")
    Optional<OutboxEvent> findByIdForUpdate(@Param("outboxId") Long outboxId);
}
