package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;
import com.ssafy._dollars.domain.order.entity.OrderNotificationOutboxStatus;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;
import java.util.Optional;
import java.util.UUID;

@Repository
public interface OrderNotificationOutboxRepository extends JpaRepository<OrderNotificationOutbox, Long>,
        OrderNotificationOutboxClaimRepository {

    Optional<OrderNotificationOutbox> findByEventId(UUID eventId);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select o from OrderNotificationOutbox o where o.id = :id")
    Optional<OrderNotificationOutbox> findByIdForUpdate(@Param("id") Long id);

    List<OrderNotificationOutbox> findTop100ByStatusOrderByNextAttemptAtAscIdAsc(
            OrderNotificationOutboxStatus status
    );
}
