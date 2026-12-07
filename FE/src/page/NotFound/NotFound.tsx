import { isMobile } from "react-device-detect";
import NotFoundDesktop from "./ui/NotFoundDesktop";
import NotFoundMobile from "./ui/NotFoundMobile";

export default function NotFound() {
  return isMobile ? <NotFoundMobile /> : <NotFoundDesktop />;
}
