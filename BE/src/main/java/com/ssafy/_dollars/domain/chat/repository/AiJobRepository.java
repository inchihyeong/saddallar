package com.ssafy._dollars.domain.chat.repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

import com.ssafy._dollars.domain.chat.entity.AiJob;
import com.ssafy._dollars.domain.chat.entity.AiJobStatus;
import com.ssafy._dollars.domain.chat.watchdog.ExpiredAiJobCandidate;

import org.springframework.data.domain.Pageable;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import jakarta.persistence.LockModeType;

@Repository
public interface AiJobRepository extends JpaRepository<AiJob, Long> {

    @Query("select j from AiJob j "
            + "where j.chatId = :chatId "
            + "and j.status in (com.ssafy._dollars.domain.chat.entity.AiJobStatus.REQUESTED, "
            + "com.ssafy._dollars.domain.chat.entity.AiJobStatus.PROCESSING)")
    Optional<AiJob> findActiveByChatId(@Param("chatId") Long chatId);

    Optional<AiJob> findByChatIdAndStatusIn(
            Long chatId,
            Collection<AiJobStatus> statuses
    );

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select j from AiJob j where j.aiJobId = :aiJobId")
    Optional<AiJob> findByIdForUpdate(@Param("aiJobId") Long aiJobId);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select j from AiJob j "
            + "where j.chatId = :chatId "
            + "and j.userMessageId = :userMessageId")
    Optional<AiJob> findByChatIdAndUserMessageIdForUpdate(
            @Param("chatId") Long chatId,
            @Param("userMessageId") Long userMessageId
    );

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select j from AiJob j "
            + "where j.chatId = :chatId "
            + "and j.status in (com.ssafy._dollars.domain.chat.entity.AiJobStatus.REQUESTED, "
            + "com.ssafy._dollars.domain.chat.entity.AiJobStatus.PROCESSING)")
    Optional<AiJob> findActiveByChatIdForUpdate(@Param("chatId") Long chatId);

    @Query("select j.aiJobId as aiJobId, j.chatId as chatId "
            + "from AiJob j "
            + "where j.status in :statuses "
            + "and j.deadlineAt <= :now "
            + "order by j.deadlineAt asc, j.aiJobId asc")
    List<ExpiredAiJobCandidate> findExpiredActiveCandidates(
            @Param("statuses") Collection<AiJobStatus> statuses,
            @Param("now") java.time.LocalDateTime now,
            Pageable pageable
    );
}
