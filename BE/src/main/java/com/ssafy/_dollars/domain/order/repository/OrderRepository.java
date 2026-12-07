package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.Order;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.util.Collection;
import java.util.List;
import java.util.Optional;

@Repository
public interface OrderRepository extends JpaRepository<Order, Long> {

    Optional<Order> findByOrderApprovalId(Long orderApprovalId);

    List<Order> findByOrderApprovalIdIn(Collection<Long> orderApprovalIds);

    Optional<Order> findByOrderExecutionId(Long orderExecutionId);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select o from Order o where o.orderExecutionId = :orderExecutionId")
    Optional<Order> findByOrderExecutionIdForUpdate(@Param("orderExecutionId") Long orderExecutionId);

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select o from Order o where o.id = :orderId")
    Optional<Order> findByIdForUpdate(@Param("orderId") Long orderId);
}
