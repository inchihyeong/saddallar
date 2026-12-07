package com.ssafy._dollars.domain.ibs.service;

import com.ssafy._dollars.domain.investment_bank.client.IbKeyValidator;
import com.ssafy._dollars.domain.investment_bank.client.IbToken;
import com.ssafy._dollars.domain.investment_bank.dto.request.AccountRegist;
import com.ssafy._dollars.domain.investment_bank.dto.response.IbsResponse;
import com.ssafy._dollars.domain.investment_bank.entity.IbCode;
import com.ssafy._dollars.domain.investment_bank.entity.Ibs;
import com.ssafy._dollars.domain.investment_bank.repository.IbsRepository;
import com.ssafy._dollars.domain.investment_bank.service.IbsService;
import com.ssafy._dollars.global.exception.BusinessException;
import com.ssafy._dollars.global.response.ErrorCode;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataAccessResourceFailureException;
import org.springframework.test.util.ReflectionTestUtils;

import java.time.LocalDateTime;
import java.util.List;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.BDDMockito.given;

@ExtendWith(MockitoExtension.class)
class IbsServiceTest {

    @Mock
    IbsRepository ibsRepository;

    @Mock
    IbKeyValidator kisValidator;

    private IbsService ibsService;

    @BeforeEach
    void setUp() {
        ibsService = new IbsService(ibsRepository, List.of());
    }

    @Test
    @DisplayName("증권사 목록을 IbsResponse 로 변환해 반환한다")
    void getIbs_returnsMappedList() {
        // given
        given(ibsRepository.findAll()).willReturn(List.of(
                ib(1, "한국투자증권", IbCode.KIS),
                ib(2, "키움증권", IbCode.KIWOOM)
        ));

        // when
        List<IbsResponse> result = ibsService.getIbs();

        // then
        assertThat(result).hasSize(2);
        assertThat(result.get(0).getId()).isEqualTo(1);
        assertThat(result.get(0).getName()).isEqualTo("한국투자증권");
        assertThat(result.get(1).getName()).isEqualTo("키움증권");
    }

    @Test
    @DisplayName("증권사가 없으면 빈 목록을 반환한다")
    void getIbs_empty() {
        given(ibsRepository.findAll()).willReturn(List.of());

        List<IbsResponse> result = ibsService.getIbs();

        assertThat(result).isEmpty();
    }

    @Test
    @DisplayName("리포지토리 예외는 그대로 전파된다")
    void getIbs_repositoryFails() {
        given(ibsRepository.findAll()).willThrow(new DataAccessResourceFailureException("DB down"));

        assertThatThrownBy(() -> ibsService.getIbs())
                .isInstanceOf(DataAccessResourceFailureException.class);
    }

    @Test
    @DisplayName("증권사 코드에 맞는 검증기에 위임하고 토큰을 돌려준다")
    void validateIbs_delegatesToValidator() {
        IbToken issued = new IbToken("token", LocalDateTime.now().plusHours(1));
        given(kisValidator.supportIbId()).willReturn(IbCode.KIS);
        given(ibsRepository.findById(1)).willReturn(Optional.of(ib(1, "한국투자증권", IbCode.KIS)));
        given(kisValidator.validate("app", "secret", "12345678", "01", "demo")).willReturn(issued);

        IbsService service = new IbsService(ibsRepository, List.of(kisValidator));
        IbToken result = service.validateIbs(
                new AccountRegist(1, "12345678", "app", "secret"),
                "01",
                "demo"
        );

        assertThat(result).isEqualTo(issued);
    }

    @Test
    @DisplayName("없는 증권사면 지원하지 않는 증권사로 알린다")
    void validateIbs_rejectsUnknownIb() {
        given(ibsRepository.findById(99)).willReturn(Optional.empty());

        assertThatThrownBy(() -> ibsService.validateIbs(
                new AccountRegist(99, "12345678", "app", "secret"),
                "01",
                "demo"
        ))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.UNSUPPORTED_IB);
    }

    @Test
    @DisplayName("검증기가 없는 증권사면 토큰을 발급하지 않는다")
    void issueToken_rejectsIbWithoutValidator() {
        given(ibsRepository.findById(2)).willReturn(Optional.of(ib(2, "키움증권", IbCode.KIWOOM)));

        assertThatThrownBy(() -> ibsService.issueToken(2, "app", "secret", "demo"))
                .isInstanceOf(BusinessException.class)
                .extracting(caught -> ((BusinessException) caught).getErrorCode())
                .isEqualTo(ErrorCode.UNSUPPORTED_IB);
    }

    private static Ibs ib(Integer id, String name, IbCode code) {
        Ibs ibs = Ibs.builder().id(id).name(name).build();
        ReflectionTestUtils.setField(ibs, "code", code);
        return ibs;
    }
}
