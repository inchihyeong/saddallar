import style from "./PageLoader.module.css";

interface PageLoaderProps {
  message: string;
}

export default function PageLoader({ message }: PageLoaderProps) {
  return (
    <div className={style.page} role="status" aria-live="polite">
      <span className={style.spinner} aria-hidden="true" />
      <p className={style.message}>{message}</p>
    </div>
  );
}
