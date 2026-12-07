import type { BalancePosition, BalanceSummary } from "../../../api/accountApi";
import PortfolioDonut from "./PortfolioDonut";
import { formatRate, formatWon, toPortfolioSlices } from "./portfolioSlices";
import style from "./PortfolioDetail.module.css";

interface Props {
  summary: BalanceSummary;
  positions: BalancePosition[];
}

/**
 * 포트폴리오 상세. 데스크톱 다이얼로그와 모바일 시트가 같은 내용을 쓴다.
 *
 * <p>도넛은 비율을 한눈에 보여 주고, 아래 표가 접힌 종목까지 전부 담는다.
 * 색으로 구분되지 않는 조각(기타)이 있어도 숫자는 표에 남는다.</p>
 */
export default function PortfolioDetail({ summary, positions }: Props) {
  const slices = toPortfolioSlices(summary, positions);
  const ranked = [...positions].sort((left, right) => right.weight - left.weight);
  const isLoss = summary.totalProfitLossRate < 0;

  return (
    <div className={style.detail}>
      <div className={style.headline}>
        <span>총 자산</span>
        <strong>{formatWon(summary.totalAsset)}</strong>
        <p className={isLoss ? style.down : style.up}>
          {formatWon(summary.totalProfitLoss)} ({formatRate(summary.totalProfitLossRate)})
        </p>
      </div>

      <div className={style.chartRow}>
        <PortfolioDonut
          slices={slices}
          centerValue={`${summary.totalQty}주`}
          centerLabel="Total"
          size={172}
        />

        {/* 조각마다 이름과 %를 붙여 둔다 — 색만으로 무엇인지 알게 두지 않는다. */}
        <ul className={style.legend}>
          {slices.map((slice) => (
            <li key={slice.key}>
              <span className={style.swatch} style={{ background: slice.color }} aria-hidden="true" />
              <span className={style.legendName}>{slice.label}</span>
              <span className={style.legendValue}>{slice.weight.toFixed(1)}%</span>
            </li>
          ))}
        </ul>
      </div>

      <dl className={style.cashRow}>
        <div>
          <dt>출금 가능</dt>
          <dd>{formatWon(summary.cash)}</dd>
        </div>
        <div>
          <dt>예수금</dt>
          <dd>{formatWon(summary.deposit)}</dd>
        </div>
        <div>
          <dt>주식 평가</dt>
          <dd>{formatWon(summary.stockEvalAmount)}</dd>
        </div>
      </dl>

      <h3 className={style.tableHeading}>보유 종목 {summary.positionCount}개</h3>

      {ranked.length === 0 ? (
        <p className={style.empty}>아직 보유한 종목이 없어요.</p>
      ) : (
        <div className={style.tableWrap}>
          <table className={style.table}>
            <thead>
              <tr>
                <th scope="col">종목</th>
                <th scope="col">수량</th>
                <th scope="col">평가금액</th>
                <th scope="col">수익률</th>
              </tr>
            </thead>
            <tbody>
              {ranked.map((position) => (
                <tr key={position.symbol}>
                  <th scope="row">
                    <span className={style.name}>{position.name}</span>
                    <span className={style.symbol}>{position.symbol}</span>
                  </th>
                  <td>{position.qty.toLocaleString("ko-KR")}주</td>
                  <td>{position.evalAmount.toLocaleString("ko-KR")}</td>
                  <td className={position.profitLossRate < 0 ? style.down : style.up}>
                    {formatRate(position.profitLossRate)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <p className={style.note}>
        비중은 현금을 포함한 총 자산 기준이에요. 시세는 증권사에서 조회한 값으로, 조회 시점에 따라
        달라질 수 있어요.
      </p>
    </div>
  );
}
