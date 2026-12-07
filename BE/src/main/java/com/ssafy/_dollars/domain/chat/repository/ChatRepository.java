package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.Chat;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Slice;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.Lock;

import java.time.LocalDateTime;
import java.util.Optional;

@Repository
public interface ChatRepository extends JpaRepository<Chat, Long> {

    Slice<Chat> findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
            Long userId,
            Long cursor,
            Pageable pageable
    );

    boolean existsByIdAndUserIdAndDeletedFalse(Long id, Long userId);

    Optional<Chat> findByIdAndUserIdAndDeletedFalse(Long id, Long userId);

    // AI chat workflows must acquire locks in the order Chat -> AiJob.
    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select c from Chat c "
            + "where c.id = :chatId "
            + "and c.userId = :userId "
            + "and c.deleted = false")
    Optional<Chat> findOwnedActiveByIdForUpdate(
            @Param("chatId") Long chatId,
            @Param("userId") Long userId
    );

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select c from Chat c where c.id = :chatId")
    Optional<Chat> findByIdForUpdate(@Param("chatId") Long chatId);

    @Transactional
    @Modifying
    @Query("update Chat c set c.deleted = true, c.updatedAt = :now "
            + "where c.id = :chatId and c.userId = :userId and c.deleted = false")
    int softDelete(
            @Param("chatId") Long chatId,
            @Param("userId") Long userId,
            @Param("now") LocalDateTime now
    );

    @Transactional
    @Modifying
    @Query("update Chat c set c.threadId = :threadId, c.updatedAt = :now "
            + "where c.id = :chatId and c.deleted = false and c.threadId is null")
    int bindThreadId(
            @Param("chatId") Long chatId,
            @Param("threadId") String threadId,
            @Param("now") LocalDateTime now
    );

    @Transactional
    @Modifying
    @Query("update Chat c set c.title = :title, c.updatedAt = :now "
            + "where c.id = :chatId and c.userId = :userId and c.deleted = false")
    int updateTitle(
            @Param("chatId") Long chatId,
            @Param("userId") Long userId,
            @Param("title") String title,
            @Param("now") LocalDateTime now
    );
}
