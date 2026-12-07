package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.BrokerOrderEvent;
import com.ssafy._dollars.domain.order.entity.BrokerOrderEventStatus;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

import java.util.List;

@Repository
public interface BrokerOrderEventRepository extends JpaRepository<BrokerOrderEvent, Long> {

    List<BrokerOrderEvent> findTop100ByProcessingStatusOrderByReceivedAtAscIdAsc(
            BrokerOrderEventStatus processingStatus
    );
}
