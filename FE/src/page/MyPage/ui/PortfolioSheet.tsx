import BottomSheet from "../../../mobile/components/BottomSheet/BottomSheet";
import PortfolioDetail from "../components/PortfolioDetail";
import type { BalancePosition, BalanceSummary } from "../../../api/accountApi";

interface Props {
  summary: BalanceSummary;
  positions: BalancePosition[];
  onClose: () => void;
}

/** 모바일에서는 포트폴리오 상세를 거의 전체 화면 시트로 띄운다. 표가 길어서다. */
export default function PortfolioSheet({ summary, positions, onClose }: Props) {
  return (
    <BottomSheet open title="포트폴리오" onClose={onClose} fullHeight>
      <PortfolioDetail summary={summary} positions={positions} />
    </BottomSheet>
  );
}
