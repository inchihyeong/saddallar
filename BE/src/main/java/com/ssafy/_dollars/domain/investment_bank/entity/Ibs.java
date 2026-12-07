package com.ssafy._dollars.domain.investment_bank.entity;


import jakarta.persistence.*;
import lombok.AccessLevel;
import lombok.Builder;
import lombok.Getter;
import lombok.NoArgsConstructor;

@Entity
@Table(name = "ibs")
@Getter
@NoArgsConstructor(access = AccessLevel.PROTECTED)
public class Ibs {

    @Id
    @GeneratedValue(strategy = GenerationType.IDENTITY)
    @Column(name = "ib_id")
    private Integer id;

    @Column(name = "ib_name", length = 20, nullable = false)
    private String name;

    @Enumerated(EnumType.STRING)
    @Column(name = "ib_code", nullable = false, length = 20)
    private IbCode code;

    @Builder
    public Ibs(Integer id, String name){
        this.id = id;
        this.name = name;
    }
}
