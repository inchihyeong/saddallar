import { useState } from "react";
import { earliestDate, rangeError, todayInSeoul } from "../../orderPeriod";
import style from "./DateRangePicker.module.css";

interface DateRange {
  startDate: string;
  endDate: string;
}

interface DateRangePickerProps {
  initial: DateRange;
  onApply: (range: DateRange) => void;
}

export default function DateRangePicker({ initial, onApply }: DateRangePickerProps) {
  const [startDate, setStartDate] = useState(initial.startDate);
  const [endDate, setEndDate] = useState(initial.endDate);
  const today = todayInSeoul();
  const earliest = earliestDate();
  const error = rangeError(startDate, endDate);

  return (
    <form
      className={style.picker}
      aria-label="조회 기간 직접 선택"
      onSubmit={(event) => {
        event.preventDefault();
        if (!error) {
          onApply({ startDate, endDate });
        }
      }}
    >
      <div className={style.fields}>
        <label className={style.field}>
          <span>시작일</span>
          <input
            type="date"
            value={startDate}
            min={earliest}
            max={endDate || today}
            onChange={(event) => setStartDate(event.target.value)}
          />
        </label>
        <span className={style.tilde} aria-hidden="true">
          ~
        </span>
        <label className={style.field}>
          <span>종료일</span>
          <input
            type="date"
            value={endDate}
            min={startDate || earliest}
            max={today}
            onChange={(event) => setEndDate(event.target.value)}
          />
        </label>
        <button type="submit" className={style.apply} disabled={error !== ""}>
          조회
        </button>
      </div>
      <p className={error ? style.error : style.hint} role={error ? "alert" : undefined}>
        {error || "최근 3개월 안에서 조회할 수 있어요."}
      </p>
    </form>
  );
}
