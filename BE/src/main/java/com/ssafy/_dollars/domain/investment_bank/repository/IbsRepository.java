package com.ssafy._dollars.domain.investment_bank.repository;


import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import org.springframework.data.jpa.repository.JpaRepository;
import org.springframework.stereotype.Repository;

@Repository
public interface IbsRepository extends JpaRepository<Ibs, Integer> {
}
