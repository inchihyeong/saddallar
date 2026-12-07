package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.Message;
import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Slice;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Modifying;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

@Repository
public interface MessageRepository extends JpaRepository<Message, Long> {

    Slice<Message> findByChatIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
            Long chatId,
            Long cursor,
            Pageable pageable
    );

    @Query("""
            select m
            from Message m
            where m.chatId = :chatId
              and m.deleted = false
              and m.id < :beforeMessageId
              and (m.source is null
                   or m.source <> com.ssafy._dollars.domain.chat.entity.MessageSource.ORDER_SYSTEM)
            order by m.id desc
            """)
    List<Message> findRecentForContext(
            @Param("chatId") Long chatId,
            @Param("beforeMessageId") Long beforeMessageId,
            Pageable pageable
    );

    Optional<Message> findByBusinessKey(String businessKey);

    Optional<Message> findByBusinessKeyAndDeletedFalse(String businessKey);

    /**
     * Inserts an order-system message only for an active, user-owned chat.  The
     * partial unique business-key index makes concurrent retries idempotent.
     */
    @Modifying
    @Transactional
    @Query(value = """
            INSERT INTO messages(
                chat_id, role, content, created_at, updated_at, is_deleted, source, business_key
            )
            SELECT :chatId, 'ASSISTANT', :content, :createdAt, :createdAt, false,
                   'ORDER_SYSTEM', :businessKey
            WHERE EXISTS (
                SELECT 1 FROM chats
                WHERE chat_id = :chatId
                  AND user_id = :userId
                  AND is_deleted = false
            )
            ON CONFLICT (business_key) WHERE business_key IS NOT NULL DO NOTHING
            """, nativeQuery = true)
    int insertOrderSystemIfActive(
            @Param("chatId") Long chatId,
            @Param("userId") Long userId,
            @Param("content") String content,
            @Param("businessKey") String businessKey,
            @Param("createdAt") LocalDateTime createdAt
    );
}
