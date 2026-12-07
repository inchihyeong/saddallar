import { Cell, Pie, PieChart, ResponsiveContainer, type PieLabelRenderProps } from "recharts";
import type { PortfolioSlice } from "./portfolioSlices";
import style from "./PortfolioDonut.module.css";

interface Props {
  slices: PortfolioSlice[];
  /** 도넛 가운데에 넣을 두 줄. 비워 두면 가운데를 비운다. */
  centerValue?: string;
  centerLabel?: string;
  size?: number;
  /** 큰 조각에만 % 를 직접 얹는다. 미리보기처럼 작을 때는 끈다. */
  showLabels?: boolean;
}

/** 이보다 얇은 조각에 글자를 얹으면 옆 조각을 침범한다. */
const LABEL_MIN_WEIGHT = 9;
const RADIAN = Math.PI / 180;

/**
 * 조각 위에 직접 얹는 라벨.
 *
 * <p>색만으로 조각을 구분하지 않게 하는 장치다. 범례가 따로 있어도 큰 조각은
 * 그림 안에서 바로 읽히는 편이 낫다. 얇은 조각은 글자가 넘쳐 옆을 침범하므로
 * 범례에만 맡긴다.</p>
 *
 * <p>Recharts 는 라벨 렌더러에 모든 좌표를 optional 로 넘긴다. 하나라도 비면
 * 놓을 자리를 계산할 수 없으므로 그 조각은 라벨 없이 지나간다.</p>
 */
const renderLabel = (props: PieLabelRenderProps) => {
  const { cx, cy, midAngle, innerRadius, outerRadius } = props;
  const slice = props.payload as unknown as PortfolioSlice | undefined;

  if (
    !slice ||
    slice.weight < LABEL_MIN_WEIGHT ||
    typeof cx !== "number" ||
    typeof cy !== "number" ||
    typeof midAngle !== "number" ||
    typeof innerRadius !== "number" ||
    typeof outerRadius !== "number"
  ) {
    return null;
  }

  const radius = innerRadius + (outerRadius - innerRadius) * 0.5;
  const x = cx + radius * Math.cos(-midAngle * RADIAN);
  const y = cy + radius * Math.sin(-midAngle * RADIAN);

  return (
    <text
      x={x}
      y={y}
      className={style.sliceLabel}
      textAnchor="middle"
      dominantBaseline="central"
    >
      {slice.weight.toFixed(0)}%
    </text>
  );
};

export default function PortfolioDonut({
  slices,
  centerValue,
  centerLabel,
  size = 180,
  showLabels = true,
}: Props) {
  return (
    <div className={style.wrap} style={{ width: size, height: size }}>
      <ResponsiveContainer width="100%" height="100%">
        <PieChart>
          <Pie
            data={slices}
            dataKey="weight"
            nameKey="label"
            cx="50%"
            cy="50%"
            innerRadius="58%"
            outerRadius="100%"
            startAngle={90}
            endAngle={-270}
            // 조각 사이를 배경색으로 갈라 두면 비슷한 색이 붙어도 경계가 남는다.
            paddingAngle={1.5}
            stroke="none"
            isAnimationActive={false}
            labelLine={false}
            label={showLabels ? renderLabel : undefined}
          >
            {slices.map((slice) => (
              <Cell key={slice.key} fill={slice.color} />
            ))}
          </Pie>
        </PieChart>
      </ResponsiveContainer>

      {(centerValue || centerLabel) && (
        <div className={style.center} aria-hidden="true">
          {centerValue && <strong>{centerValue}</strong>}
          {centerLabel && <span>{centerLabel}</span>}
        </div>
      )}
    </div>
  );
}
