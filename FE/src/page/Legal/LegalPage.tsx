import { ArrowLeft } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import type { LegalDocument } from "./legalDocuments";
import style from "./Legal.module.css";

interface LegalPageProps {
  legal: LegalDocument;
}

/**
 * 이용약관·개인정보 처리방침 화면. 로그인하지 않아도 볼 수 있다.
 *
 * <p>로그인 화면의 "계속하면 이용약관 및 개인정보 처리방침에 동의하게 됩니다"가
 * 이곳을 가리킨다. 동의를 받는 문서라 로그인 전에 읽을 수 있어야 한다.</p>
 */
export default function LegalPage({ legal }: LegalPageProps) {
  const navigate = useNavigate();

  // 로그인 화면에서 왔으면 거기로 돌아간다. 주소로 바로 들어왔으면 돌아갈 곳이 없어 처음으로 간다.
  const goBack = () => {
    if (window.history.length > 1) {
      navigate(-1);
    } else {
      navigate("/");
    }
  };

  return (
    <main className={style.page}>
      <article className={style.document}>
        <button type="button" className={style.back} onClick={goBack}>
          <ArrowLeft size={16} aria-hidden="true" />
          돌아가기
        </button>

        <header className={style.header}>
          <h1>{legal.title}</h1>
          <p className={style.effective}>{legal.effectiveDate}부터 적용</p>
          <p className={style.intro}>{legal.intro}</p>
        </header>

        {legal.sections.map((section) => (
          <section className={style.section} key={section.heading}>
            <h2>{section.heading}</h2>
            <ul>
              {section.items.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </section>
        ))}

        <footer className={style.footer}>
          <Link to={legal.related.to}>{legal.related.label}</Link>
        </footer>
      </article>
    </main>
  );
}
