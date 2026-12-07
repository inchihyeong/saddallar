import style from "../css/company.module.css";

type SetupProgressProps = { currentStep: 2 | 3 };
const steps = ["로그인 완료", "증권사 선택", "연동 정보 입력"];

export default function SetupProgress({ currentStep }: SetupProgressProps) {
  return (
    <ol className={style.progress} aria-label="첫 설정 진행 단계">
      {steps.map((label, index) => {
        const number = index + 1;
        const complete = number < currentStep;
        const active = number === currentStep;
        return (
          <li key={label} className={active ? style.activeStep : undefined}>
            <div className={style.stepTop}>
              <span className={style.stepCircle} aria-current={active ? "step" : undefined}>
                {complete ? <svg viewBox="0 0 20 20" aria-hidden="true"><path d="m5 10 3 3 7-7" /></svg> : number}
              </span>
              {index < steps.length - 1 && <span className={style.connector} />}
            </div>
            <span className={style.stepLabel}>{label}</span>
          </li>
        );
      })}
    </ol>
  );
}
