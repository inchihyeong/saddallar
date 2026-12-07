package com.ssafy._dollars.domain.account.repository;

import java.util.Optional;

import org.springframework.data.jpa.repository.JpaRepository;

import com.ssafy._dollars.domain.account.entity.Account;

public interface AccountRepository extends JpaRepository<Account, Integer> {

    Optional<Account> findByUserId(Long userId);

    boolean existsByUserId(Long userId);
}
