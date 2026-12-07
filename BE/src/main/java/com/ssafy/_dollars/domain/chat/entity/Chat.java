package com.ssafy._dollars.domain.chat.entity;

import com.ssafy._dollars.global.entity.BaseTimeEntity;

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.GeneratedValue;
import jakarta.persistence.GenerationType;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "chats")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Chat extends BaseTimeEntity {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "chat_id")
    private Long id;

    @Column(name = "user_id", nullable = false)
    private Long userId;

    @Column(name = "chat_title", nullable = false, length = 50)
    private String title;

    @Column(name = "thread_id", length = 64)
    private String threadId;

    @Column(name = "is_deleted", nullable = false)
    private boolean deleted;

    @Builder
    private Chat(Long userId, String title) {
        this.userId = userId;
        this.title = title;
        this.deleted = false;
    }

    public void changeTitle(String title) {
        this.title = title;
    }

    public void delete() {
        this.deleted = true;
    }
}
