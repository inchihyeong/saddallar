package com.ssafy._dollars.domain.investment_bank.dto.response;


import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import lombok.Builder;
import lombok.Getter;

@Getter
@Builder
public class IbsResponse {
    private Integer id;

    private String name;

    public static IbsResponse from(Ibs ibs){
        return IbsResponse.builder()
                .id(ibs.getId())
                .name(ibs.getName())
                .build();
    }
}
