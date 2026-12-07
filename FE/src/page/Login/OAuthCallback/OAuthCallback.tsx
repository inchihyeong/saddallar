import PageLoader from "../../../components/PageLoader/PageLoader";
import { useGoogleCallback } from "../hooks/useSocialLogin";

export default function OAuthCallback() {
  useGoogleCallback();

  return <PageLoader message="로그인 처리 중이에요..." />;
}
