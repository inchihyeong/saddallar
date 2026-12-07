/*
 * 이용약관·개인정보 처리방침 본문.
 *
 * 초안이다 — 법률 검토를 거친 문서가 아니다. 서비스 코드에서 확인한 사실만 적었고,
 * 동작이 바뀌면 여기도 같이 고친다. 근거가 되는 곳:
 *   - 수집 항목: types/User.ts(로그인), page/company/api/companyApi.ts(계좌 연결)
 *   - App Key·Secret 암호화: 백엔드 KisCredentialCrypto (AES-256-GCM)
 *   - AI 모델: agent-server GMS_BASE_URL (SSAFY GMS → OpenAI)
 *   - 승인안 3분 만료: mcp-server tools/order.py DRAFT_TTL
 *   - 1회 100만원 한도: 백엔드 OrderGuard (ORDER_MAX_AMOUNT)
 *   - 탈퇴 시 처리: page/MyPage/api/userApi.ts withdrawMe, useMyPage 의 안내 문구
 */

export interface LegalSection {
  heading: string;
  items: readonly string[];
}

export interface LegalDocument {
  title: string;
  effectiveDate: string;
  intro: string;
  sections: readonly LegalSection[];
  /** 함께 읽을 문서. 약관에서는 처리방침으로, 처리방침에서는 약관으로 잇는다. */
  related: { label: string; to: string };
}

const EFFECTIVE_DATE = "2026년 9월 28일";

export const TERMS: LegalDocument = {
  title: "이용약관",
  effectiveDate: EFFECTIVE_DATE,
  intro:
    "이 약관은 사달라(이하 “서비스”)를 이용하는 데 필요한 기본 사항을 정합니다. " +
    "사달라는 SSAFY 15기 교육 과정에서 만든 프로젝트 서비스입니다.",
  sections: [
    {
      heading: "1. 서비스 내용",
      items: [
        "대화로 국내 주식의 시세·기본 지표·가격 흐름·증권사 투자의견·뉴스를 조회할 수 있습니다.",
        "연결한 증권 계좌의 잔고, 보유 종목, 주문·체결 내역을 보여 줍니다.",
        "요청하면 주문 승인안을 만들어 드립니다. 주문은 이용자가 직접 승인해야 증권사에 전송됩니다.",
        "교육 목적으로 운영하는 서비스라 기능이 바뀌거나 사전 안내 없이 중단될 수 있습니다.",
      ],
    },
    {
      heading: "2. 투자 정보와 책임",
      items: [
        "서비스가 보여 주는 정보는 판단을 돕기 위한 참고 자료이며, 특정 종목의 매수·매도를 권유하지 않습니다.",
        "증권사 투자의견과 목표주가는 해당 증권사가 낸 의견을 출처와 함께 전하는 것이며, 서비스의 판단이 아닙니다.",
        "투자 판단과 그 결과에 대한 책임은 이용자 본인에게 있습니다.",
      ],
    },
    {
      heading: "3. 주문",
      items: [
        "AI는 주문 승인안만 만들고 스스로 주문하지 않습니다. 승인 화면에서 이용자가 승인해야 주문이 접수됩니다.",
        "승인안은 만든 뒤 3분이 지나면 만료되어 승인할 수 없습니다.",
        "사고를 막기 위해 1회 주문 금액이 100만 원을 넘는 주문은 접수하지 않습니다.",
        "체결 여부와 체결 가격은 증권사 기준이며, 네트워크나 증권사 사정으로 서비스에 늦게 반영될 수 있습니다.",
        "미체결 주문의 취소·정정은 서비스에서 지원하지 않습니다. 한국투자증권 앱(HTS·MTS)을 이용해 주세요.",
      ],
    },
    {
      heading: "4. 증권 계좌 연결",
      items: [
        "현재는 한국투자증권 계좌만 연결할 수 있습니다.",
        "본인 명의의 계좌와 본인이 발급받은 App Key·App Secret만 연결해야 합니다.",
        "App Key·App Secret은 계좌에 접근할 수 있는 정보입니다. 다른 사람에게 알려 주지 말고, 유출이 의심되면 증권사에서 바로 재발급해 주세요.",
      ],
    },
    {
      heading: "5. 금지 행위",
      items: [
        "다른 사람의 계정·계좌·App Key를 사용하는 행위",
        "비정상적으로 많은 요청을 보내는 등 서비스 운영을 방해하는 행위",
        "주문 한도·승인 절차 같은 서비스의 안전장치를 우회하려는 행위",
      ],
    },
    {
      heading: "6. 서비스의 한계",
      items: [
        "시세·지표·뉴스는 증권사와 외부 검색에서 받아 온 정보라 늦거나 틀릴 수 있습니다.",
        "AI 답변은 틀릴 수 있습니다. 중요한 정보는 증권사 앱에서 한 번 더 확인해 주세요.",
        "장이 열리지 않은 시간에는 주문 승인안을 만들 수 없고, 시세는 직전 거래일 종가로 보여 줍니다.",
      ],
    },
    {
      heading: "7. 탈퇴",
      items: [
        "마이페이지에서 언제든 탈퇴할 수 있습니다. 탈퇴할 때 정보를 어떻게 처리하는지는 개인정보 처리방침을 따릅니다.",
      ],
    },
  ],
  related: { label: "개인정보 처리방침 보기", to: "/privacy" },
};

export const PRIVACY: LegalDocument = {
  title: "개인정보 처리방침",
  effectiveDate: EFFECTIVE_DATE,
  intro: "사달라는 서비스를 제공하는 데 필요한 정보만 받고, 받은 목적 안에서만 씁니다.",
  sections: [
    {
      heading: "1. 받는 정보",
      items: [
        "Google 로그인: 이름, 이메일 주소, 프로필 이미지",
        "증권 계좌 연결: 증권사, 계좌번호, App Key, App Secret",
        "서비스 이용 중: 대화 내용, 주문 승인안, 주문·체결 기록",
      ],
    },
    {
      heading: "2. 쓰는 목적",
      items: [
        "로그인과 이용자 확인",
        "증권사 API로 시세·잔고를 조회하고 주문을 전송",
        "대화에 대한 AI 답변 생성",
        "주문 상태 확인과 체결 알림",
      ],
    },
    {
      heading: "3. 보관과 보호",
      items: [
        "App Key·App Secret은 AES-256-GCM으로 암호화해 저장하고, 증권사 API를 호출할 때만 복호화합니다.",
        "App Key·App Secret은 AI 모델에 전달하지 않습니다.",
      ],
    },
    {
      heading: "4. 밖으로 전달되는 정보",
      items: [
        "한국투자증권: 시세·잔고 조회와 주문 전송을 위해, 연결한 계좌 정보로 증권사 API를 호출합니다.",
        "AI 모델: 답변을 만들기 위해 대화 내용과 답변에 필요한 조회 결과가 SSAFY GMS를 거쳐 OpenAI 모델로 전달됩니다.",
        "이 밖의 곳에 이용자의 정보를 팔거나 넘기지 않습니다.",
      ],
    },
    {
      heading: "5. 탈퇴할 때",
      items: [
        "연결된 증권 계좌와 App Key·App Secret은 삭제되고, 로그인 정보는 폐기됩니다.",
        "대화 기록은 더 이상 볼 수 없게 됩니다.",
      ],
    },
    {
      heading: "6. 이용자가 할 수 있는 것",
      items: [
        "마이페이지에서 연결한 증권 계좌를 확인하고 바꿀 수 있습니다.",
        "언제든 탈퇴해 정보 처리를 멈출 수 있습니다.",
      ],
    },
    {
      heading: "7. 운영",
      items: ["SSAFY 15기 핀테크 D103팀"],
    },
  ],
  related: { label: "이용약관 보기", to: "/terms" },
};
