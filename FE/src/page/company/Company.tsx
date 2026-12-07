import { isMobile } from "react-device-detect";
import CompanyDesktop from "./ui/CompanyDesktop";
import CompanyMobile from "./ui/CompanyMobile";

export default function Company() {
  return isMobile ? <CompanyMobile /> : <CompanyDesktop />;
}
