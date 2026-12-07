import { Component, type ErrorInfo, type ReactNode } from "react";
import logo from "../../assets/logo.svg";
import style from "./ErrorBoundary.module.css";

interface ErrorBoundaryProps {
  children: ReactNode;
}

interface ErrorBoundaryState {
  hasError: boolean;
}

/**
 * 화면을 그리다 예외가 나도 흰 화면만 남지 않게 한다.
 *
 * <p>React 는 렌더링 중 예외가 나면 트리 전체를 내린다. 경계가 없으면 사용자는
 * 빈 화면만 보고 무엇을 해야 할지 모른다. 새로고침과 처음으로 가기를 준다.</p>
 *
 * <p>이벤트 핸들러와 비동기 코드의 예외는 여기서 잡히지 않는다. 그쪽은 각 화면이
 * 이미 에러 상태와 다시 시도 버튼으로 보여 준다.</p>
 */
export default class ErrorBoundary extends Component<
  ErrorBoundaryProps,
  ErrorBoundaryState
> {
  state: ErrorBoundaryState = { hasError: false };

  static getDerivedStateFromError(): ErrorBoundaryState {
    return { hasError: true };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    // 원인을 찾을 수 있게 콘솔에는 남긴다. 화면에는 내부 내용을 보이지 않는다.
    console.error("[ErrorBoundary]", error, info.componentStack);
  }

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <main className={style.page} role="alert">
        <img className={style.logo} src={logo} alt="" />
        <h1 className={style.title}>화면을 불러오지 못했어요</h1>
        <p className={style.description}>
          일시적인 문제일 수 있어요. 새로고침하면 대부분 다시 열려요.
        </p>
        <div className={style.actions}>
          <button
            type="button"
            className={style.primary}
            onClick={() => window.location.reload()}
          >
            새로고침
          </button>
          {/* 라우터 상태가 망가졌을 수 있어 Link 대신 페이지를 새로 연다. */}
          <a className={style.secondary} href="/">
            처음으로
          </a>
        </div>
      </main>
    );
  }
}
