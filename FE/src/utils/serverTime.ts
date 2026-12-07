/**
 * 서버가 준 시각 문자열을 Date 로 바꾼다.
 *
 * <p><b>임시 조치다.</b> 근본 원인은 서버가 UTC 로 만든 시각을 존 표시 없이
 * 보내는 것이고, 응답 DTO 의 타입을 {@code Instant} 나 {@code OffsetDateTime} 으로
 * 바꾸면 이 함수 없이도 모든 클라이언트가 정확해진다.</p>
 *
 * <p>지금 벌어지는 일: 서버 시계가 {@code Clock.systemUTC()} 라 모든 시각이 UTC 로
 * 만들어지는데, DTO 타입이 {@code LocalDateTime} 이라 JSON 에는 존 표시가 빠진 채
 * {@code "2026-09-22T05:54:00"} 로 나간다. 존 표시가 없는 문자열을 {@code new Date()}
 * 에 넣으면 명세상 <b>로컬 시간</b>으로 읽으므로, 한국에서는 9시간 이른 시각이 된다.
 * 표시가 어긋나는 데서 끝나지 않고, 주문 승인의 {@code expiresAt} 처럼 현재 시각과
 * 비교하는 값은 항상 과거가 되어 만들어지자마자 만료로 처리된다.</p>
 *
 * <p>존 표시가 이미 있으면 그대로 둔다. 서버가 {@code Z} 나 {@code +09:00} 을 붙여
 * 보내기 시작하면 이 함수는 저절로 비켜난다 — 그때 호출부를 되돌릴 필요가 없다.</p>
 *
 * <p>⚠️ 다만 서버가 <b>타입은 그대로 두고 시계만</b> KST 로 바꾸면
 * ({@code Clock.system(ZoneId.of("Asia/Seoul"))}) 이 함수가 반대 방향으로 9시간을
 * 틀리게 만든다. 존 표시가 여전히 없어서 UTC 로 오해하기 때문이다. 서버 시각 처리를
 * 손볼 때는 반드시 존 표시를 함께 붙여야 한다. {@link assertFreshDeadline} 이
 * 개발 중에 그 상황을 잡아 준다.</p>
 */
export const parseServerTime = (value: string): Date => {
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(value);
  return new Date(hasZone ? value : `${value}Z`);
};

/** 서버가 시각을 못 만들어 null 을 준 경우 등, 깨진 값이 화면으로 새지 않게 한다. */
export const isValidDate = (date: Date): boolean => !Number.isNaN(date.getTime());

/** 승인 만료처럼 "곧" 일어날 일이 이 범위를 벗어나면 존 해석이 어긋난 것으로 본다. */
const PLAUSIBLE_DEADLINE_WINDOW_MS = 60 * 60 * 1000;

/**
 * 임박한 마감 시각이 말이 되는 범위인지 개발 중에만 확인한다.
 *
 * <p>주문 승인은 길어야 몇 분이다. 남은 시간이 한 시간을 넘거나 한 시간 이상
 * 과거라면 값이 틀린 게 아니라 <b>존 해석이 어긋난</b> 것이다. 서버가 시각 처리를
 * 바꿨는데 존 표시를 안 붙였을 때 조용히 지나가지 않도록 여기서 소리를 낸다.</p>
 */
export const assertFreshDeadline = (label: string, deadlineMs: number): void => {
  if (!import.meta.env.DEV) return;

  const drift = deadlineMs - Date.now();
  if (Math.abs(drift) <= PLAUSIBLE_DEADLINE_WINDOW_MS) return;

  console.warn(
    `[serverTime] ${label} 의 마감이 ${Math.round(drift / 1000 / 60)}분 뒤로 계산됐습니다. ` +
      "서버가 보내는 시각의 타임존 표기가 바뀌었을 수 있습니다 — utils/serverTime.ts 를 확인하세요.",
  );
};
