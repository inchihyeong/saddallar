import type { OrderPeriod } from "./api/ordersApi";

export const PERIOD_OPTIONS = [
  { days: 1, label: "오늘" },
  { days: 7, label: "7일" },
  { days: 30, label: "30일" },
  { days: 90, label: "3개월" },
] as const;

// 서버와 같은 한도다. 주문체결조회는 최근 3개월(오늘 포함 90일) 안만 조회된다.
export const MAX_DAYS = 90;
const DEFAULT_RANGE_DAYS = 30;

// 서버는 한국 날짜로 "오늘"을 판단한다. 기기 시간대가 달라도 같은 날을 보게 한다.
export const todayInSeoul = () =>
  new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Seoul" }).format(new Date());

export const shiftDays = (date: string, days: number) => {
  const shifted = new Date(`${date}T00:00:00Z`);
  shifted.setUTCDate(shifted.getUTCDate() + days);
  return shifted.toISOString().slice(0, 10);
};

export const earliestDate = () => shiftDays(todayInSeoul(), -(MAX_DAYS - 1));

export const rangeError = (startDate: string, endDate: string) => {
  if (!startDate || !endDate) {
    return "시작일과 종료일을 모두 선택해 주세요.";
  }
  if (startDate > endDate) {
    return "시작일이 종료일보다 늦어요.";
  }
  if (endDate > todayInSeoul()) {
    return "오늘 이후 날짜는 조회할 수 없어요.";
  }
  if (startDate < earliestDate()) {
    return "최근 3개월 안의 날짜만 조회할 수 있어요.";
  }
  return "";
};

export const defaultRange = (period: OrderPeriod) => {
  if ("startDate" in period) {
    return { startDate: period.startDate, endDate: period.endDate };
  }
  const endDate = todayInSeoul();
  return { startDate: shiftDays(endDate, -(DEFAULT_RANGE_DAYS - 1)), endDate };
};

const shortDate = (date: string, thisYear: string) => {
  const [year, month, day] = date.split("-");
  const monthDay = `${Number(month)}.${Number(day)}`;
  return year === thisYear ? monthDay : `${year.slice(2)}.${monthDay}`;
};

export const rangeLabel = (startDate: string, endDate: string) => {
  const thisYear = todayInSeoul().slice(0, 4);
  return `${shortDate(startDate, thisYear)} ~ ${shortDate(endDate, thisYear)}`;
};
