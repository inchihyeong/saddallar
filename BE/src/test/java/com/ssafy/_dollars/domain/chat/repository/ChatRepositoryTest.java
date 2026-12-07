package com.ssafy._dollars.domain.chat.repository;

import com.ssafy._dollars.domain.chat.entity.Chat;
import jakarta.persistence.EntityManager;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.data.jpa.test.autoconfigure.DataJpaTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.data.domain.PageRequest;
import org.springframework.data.domain.Slice;
import org.springframework.data.jpa.repository.config.EnableJpaAuditing;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.LocalDateTime;

import static org.assertj.core.api.Assertions.assertThat;

@DataJpaTest
@ActiveProfiles("test")
class ChatRepositoryTest {

    private static final Long ME = 1L;
    private static final Long OTHER = 2L;

    @TestConfiguration
    @EnableJpaAuditing
    static class AuditingConfig {
    }

    @Autowired
    private ChatRepository chatRepository;

    @Autowired
    private EntityManager entityManager;

    @Test
    @DisplayName("내 방 중 삭제되지 않은 방만 최신순으로 조회한다")
    void returnsOnlyOwnActiveChatsNewestFirst() {
        save(ME, "첫 번째", false);
        save(ME, "두 번째", false);
        save(OTHER, "남의 방", false);
        save(ME, "삭제한 방", true);
        save(ME, "세 번째", false);

        Slice<Chat> slice = chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                ME, Long.MAX_VALUE, PageRequest.of(0, 10)
        );

        assertThat(slice.getContent()).extracting(Chat::getTitle)
                .containsExactly("세 번째", "두 번째", "첫 번째");
        assertThat(slice.hasNext()).isFalse();
    }

    @Test
    @DisplayName("커서보다 작은 번호의 방만 조회한다")
    void returnsOnlyChatsOlderThanCursor() {
        save(ME, "1", false);
        save(ME, "2", false);
        Chat third = save(ME, "3", false);
        save(ME, "4", false);

        Slice<Chat> slice = chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                ME, third.getId(), PageRequest.of(0, 10)
        );

        assertThat(slice.getContent()).extracting(Chat::getTitle).containsExactly("2", "1");
    }

    @Test
    @DisplayName("size 보다 방이 많으면 size 개만 주고 hasNext=true 이다")
    void hasNextWhenMoreChatsThanSize() {
        save(ME, "1", false);
        save(ME, "2", false);
        save(ME, "3", false);

        Slice<Chat> slice = chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                ME, Long.MAX_VALUE, PageRequest.of(0, 2)
        );

        assertThat(slice.getContent()).extracting(Chat::getTitle).containsExactly("3", "2");
        assertThat(slice.hasNext()).isTrue();
    }

    @Test
    @DisplayName("내 방을 삭제하면 1을 돌려주고 is_deleted 와 updatedAt 이 갱신된다")
    void softDeletesOwnChat() {
        Chat chat = save(ME, "지울 방", false);
        LocalDateTime now = LocalDateTime.of(2026, 9, 16, 12, 0);

        int updated = chatRepository.softDelete(chat.getId(), ME, now);

        assertThat(updated).isEqualTo(1);

        Chat reloaded = reload(chat.getId());
        assertThat(reloaded.isDeleted()).isTrue();
        assertThat(reloaded.getUpdatedAt()).isEqualTo(now);
    }

    @Test
    @DisplayName("남의 방은 삭제되지 않고 0을 돌려준다")
    void doesNotDeleteOtherUsersChat() {
        Chat chat = save(OTHER, "남의 방", false);

        int updated = chatRepository.softDelete(chat.getId(), ME, LocalDateTime.now());

        assertThat(updated).isZero();
        assertThat(reload(chat.getId()).isDeleted()).isFalse();
    }

    @Test
    @DisplayName("이미 삭제된 방은 0을 돌려준다")
    void doesNotDeleteAlreadyDeletedChat() {
        Chat chat = save(ME, "이미 지운 방", true);

        int updated = chatRepository.softDelete(chat.getId(), ME, LocalDateTime.now());

        assertThat(updated).isZero();
    }

    @Test
    @DisplayName("없는 방은 0을 돌려준다")
    void doesNotDeleteMissingChat() {
        int updated = chatRepository.softDelete(999L, ME, LocalDateTime.now());

        assertThat(updated).isZero();
    }

    @Test
    @DisplayName("삭제한 방은 목록 조회에서 빠진다")
    void deletedChatDisappearsFromList() {
        save(ME, "남길 방", false);
        Chat target = save(ME, "지울 방", false);

        chatRepository.softDelete(target.getId(), ME, LocalDateTime.now());

        Slice<Chat> slice = chatRepository.findByUserIdAndDeletedFalseAndIdLessThanOrderByIdDesc(
                ME, Long.MAX_VALUE, PageRequest.of(0, 10)
        );

        assertThat(slice.getContent()).extracting(Chat::getTitle).containsExactly("남길 방");
    }

    @Test
    @DisplayName("내 방 제목을 바꾸면 1을 돌려주고 updatedAt 이 갱신되며 삭제 상태는 그대로다")
    void updatesOwnActiveChatTitle() {
        Chat chat = save(ME, "옛 제목", false);
        LocalDateTime now = LocalDateTime.of(2026, 9, 18, 9, 0);

        int updated = chatRepository.updateTitle(chat.getId(), ME, "새 제목", now);

        assertThat(updated).isEqualTo(1);
        Chat reloaded = reload(chat.getId());
        assertThat(reloaded.getTitle()).isEqualTo("새 제목");
        assertThat(reloaded.getUpdatedAt()).isEqualTo(now);
        assertThat(reloaded.isDeleted()).isFalse();
    }

    @Test
    @DisplayName("남의 방과 삭제된 방은 제목이 바뀌지 않고 0을 돌려주며 삭제된 방은 되살아나지 않는다")
    void doesNotUpdateOtherUsersOrDeletedChatTitle() {
        Chat others = save(OTHER, "남의 제목", false);
        Chat deleted = save(ME, "지운 방", true);

        assertThat(chatRepository.updateTitle(others.getId(), ME, "탈취", LocalDateTime.now())).isZero();
        assertThat(chatRepository.updateTitle(deleted.getId(), ME, "부활", LocalDateTime.now())).isZero();

        assertThat(reload(others.getId()).getTitle()).isEqualTo("남의 제목");
        Chat reloadedDeleted = reload(deleted.getId());
        assertThat(reloadedDeleted.getTitle()).isEqualTo("지운 방");
        assertThat(reloadedDeleted.isDeleted()).isTrue();
    }

    @Test
    @DisplayName("내 방이면서 삭제되지 않은 방만 조회된다")
    void findsOnlyOwnActiveChat() {
        Chat mine = save(ME, "내 방", false);
        Chat others = save(OTHER, "남의 방", false);
        Chat deleted = save(ME, "지운 방", true);

        assertThat(chatRepository.findByIdAndUserIdAndDeletedFalse(mine.getId(), ME)).isPresent();
        assertThat(chatRepository.findByIdAndUserIdAndDeletedFalse(others.getId(), ME)).isEmpty();
        assertThat(chatRepository.findByIdAndUserIdAndDeletedFalse(deleted.getId(), ME)).isEmpty();
    }

    @Test
    @DisplayName("비관적 락 조회는 내 활성 채팅만 반환한다")
    void findsOwnedActiveChatForUpdate() {
        Chat mine = save(ME, "잠글 방", false);
        Chat others = save(OTHER, "남의 방", false);
        Chat deleted = save(ME, "지운 방", true);

        assertThat(chatRepository.findOwnedActiveByIdForUpdate(mine.getId(), ME))
                .isPresent();
        assertThat(chatRepository.findOwnedActiveByIdForUpdate(others.getId(), ME))
                .isEmpty();
        assertThat(chatRepository.findOwnedActiveByIdForUpdate(deleted.getId(), ME))
                .isEmpty();
    }

    @Test
    @DisplayName("AI event용 비관적 락 조회는 소유자나 삭제 여부와 무관하게 방을 잠근다")
    void findsChatForUpdateWithoutOwnershipOrActiveFilter() {
        Chat mine = save(ME, "내 방", false);
        Chat deleted = save(ME, "삭제된 방", true);

        assertThat(chatRepository.findByIdForUpdate(mine.getId())).isPresent();
        assertThat(chatRepository.findByIdForUpdate(deleted.getId())).isPresent();
        assertThat(chatRepository.findByIdForUpdate(999_999L)).isEmpty();
    }

    private Chat reload(Long chatId) {
        entityManager.flush();
        entityManager.clear();
        return chatRepository.findById(chatId).orElseThrow();
    }

    @Test
    @DisplayName("내 방이면서 삭제되지 않았을 때만 존재한다고 판단한다")
    void existsOnlyForOwnActiveChat() {
        Chat mine = save(ME, "내 방", false);
        Chat others = save(OTHER, "남의 방", false);
        Chat deleted = save(ME, "지운 방", true);

        assertThat(chatRepository.existsByIdAndUserIdAndDeletedFalse(mine.getId(), ME)).isTrue();
        assertThat(chatRepository.existsByIdAndUserIdAndDeletedFalse(others.getId(), ME)).isFalse();
        assertThat(chatRepository.existsByIdAndUserIdAndDeletedFalse(deleted.getId(), ME)).isFalse();
        assertThat(chatRepository.existsByIdAndUserIdAndDeletedFalse(999_999L, ME)).isFalse();
    }

    private Chat save(Long userId, String title, boolean deleted) {
        Chat chat = Chat.builder()
                .userId(userId)
                .title(title)
                .build();
        ReflectionTestUtils.setField(chat, "deleted", deleted);
        return chatRepository.save(chat);
    }
}
