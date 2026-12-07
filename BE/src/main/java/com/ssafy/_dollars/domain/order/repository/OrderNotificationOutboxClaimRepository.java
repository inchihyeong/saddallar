package com.ssafy._dollars.domain.order.repository;

import com.ssafy._dollars.domain.order.entity.OrderNotificationOutbox;

import java.time.Instant;
import java.util.List;

public interface OrderNotificationOutboxClaimRepository {

    List<OrderNotificationOutbox> findClaimableForUpdate(Instant now, int batchSize);
}
