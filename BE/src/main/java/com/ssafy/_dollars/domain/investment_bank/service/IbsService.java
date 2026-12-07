package com.ssafy._dollars.domain.investment_bank.service;

import com.ssafy._dollars.domain.investment_bank.client.IbKeyValidator;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.dto.request.AccountRegist;
import com.ssafy._dollars.domain.investment_bank.dto.response.IbsResponse;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.List;
import java.util.Map;
import java.util.stream.Collectors;

@Service
public class IbsService {

    private final IbsRepository ibsRepository;
    private final Map<IbCode, IbKeyValidator> validators;

    public IbsService(IbsRepository ibsRepository, List<IbKeyValidator> validatorList) {
        this.ibsRepository = ibsRepository;
        this.validators = validatorList.stream()
                .collect(Collectors.toMap(IbKeyValidator::supportIbId, v -> v));
    }

    @Transactional(readOnly = true)
    public List<IbsResponse> getIbs(){
        return ibsRepository.findAll()
                .stream()
                .map(IbsResponse::from)
                .toList();
    }

    public IbToken validateIbs(AccountRegist req, String accountProductCode, String tradingEnvironment) {
        Ibs ib = ibsRepository.findById(req.ibId())
                .orElseThrow(() -> new BusinessException(ErrorCode.UNSUPPORTED_IB));

        IbKeyValidator validator = validators.get(ib.getCode());
        if (validator == null) {
            throw new BusinessException(ErrorCode.UNSUPPORTED_IB);
        }

        return validator.validate(
                req.appKey(),
                req.secretKey(),
                req.accountNumber(),
                accountProductCode,
                tradingEnvironment
        );
    }

    public IbToken issueToken(
            Integer ibId,
            String appKey,
            String secretKey,
            String tradingEnvironment
    ) {
        Ibs ib = ibsRepository.findById(ibId)
                .orElseThrow(() -> new BusinessException(ErrorCode.UNSUPPORTED_IB));
        IbKeyValidator validator = validators.get(ib.getCode());
        if (validator == null) {
            throw new BusinessException(ErrorCode.UNSUPPORTED_IB);
        }
        return validator.issueToken(appKey, secretKey, tradingEnvironment);
    }
}
