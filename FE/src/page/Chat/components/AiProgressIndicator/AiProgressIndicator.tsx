import logo from "../../../../assets/logo.svg";
import type {
  AiExecutionProgress,
  AiToolProgress,
} from "../../api/chatEvents";
import style from "./AiProgressIndicator.module.css";

interface ToolLabel {
  running: string;
  completed: string;
  failed: string;
}

const TOOL_LABELS: Record<string, ToolLabel> = {
  KIS_STOCK_PRICE: {
    running: "현재 주가를 확인하고 있어요",
    completed: "현재 주가를 확인했어요",
    failed: "현재 주가 확인에 실패했어요",
  },
};

const DEFAULT_TOOL_LABEL: ToolLabel = {
  running: "필요한 정보를 확인하고 있어요",
  completed: "필요한 정보를 확인했어요",
  failed: "정보 확인에 실패했어요",
};

const labelFor = (tool: AiToolProgress) =>
  (TOOL_LABELS[tool.toolCode] ?? DEFAULT_TOOL_LABEL)[tool.status.toLowerCase() as keyof ToolLabel];

const executionLabel = (progress: AiExecutionProgress | null) => {
  if (progress?.status === "COMPLETED") {
    return "답변을 정리하고 있어요";
  }

  if (progress?.status === "FAILED") {
    return "답변을 마무리하지 못했어요";
  }

  return "답변을 준비하고 있어요";
};

interface AiProgressIndicatorProps {
  progress: AiExecutionProgress | null;
}

export default function AiProgressIndicator({
  progress,
}: AiProgressIndicatorProps) {
  return (
    <div className={style.progress} role="status" aria-live="polite">
      <div className={style.header}>
        <img className={style.logo} src={logo} alt="" />
        <span className={style.dots} aria-hidden="true">
          <span />
          <span />
          <span />
        </span>
        <span className={style.headerText}>{executionLabel(progress)}</span>
      </div>

      {progress !== null && progress.tools.length > 0 && (
        <ul className={style.toolList} aria-label="AI 작업 진행 상황">
          {progress.tools.map((tool) => (
            <li
              key={tool.toolCallId}
              className={`${style.tool} ${style[tool.status.toLowerCase()]}`}
            >
              <span className={style.toolIcon} aria-hidden="true">
                {tool.status === "RUNNING"
                  ? "●"
                  : tool.status === "COMPLETED"
                    ? "✓"
                    : "!"}
              </span>
              <span>{labelFor(tool)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
