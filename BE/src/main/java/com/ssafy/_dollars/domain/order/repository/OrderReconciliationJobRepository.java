package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.OrderReconciliationJob;
import jakarta.persistence.LockModeType;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.data.jpa.repository.Lock;
import org.springframework.data.jpa.repository.Query;
import org.springframework.data.repository.query.Param;
import org.springframework.stereotype.Repository;

import java.util.Optional;

@Repository
public interface OrderReconciliationJobRepository extends JpaRepository<OrderReconciliationJob, Long> {

    @Lock(LockModeType.PESSIMISTIC_WRITE)
    @Query("select j from OrderReconciliationJob j where j.orderId = :orderId")
    Optional<OrderReconciliationJob> findByOrderIdForUpdate(@Param("orderId") Long orderId);
}
