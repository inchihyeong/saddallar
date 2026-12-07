import { createRoot } from "react-dom/client";
import "./style.css";
import App from "./App.tsx";
import { BrowserRouter } from "react-router-dom";
import ErrorBoundary from "./components/ErrorBoundary/ErrorBoundary";

createRoot(document.getElementById("root")!).render(
  <BrowserRouter>
    {/* 어느 화면에서 예외가 나도 흰 화면 대신 복구 방법을 보여 준다. */}
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </BrowserRouter>,
);
