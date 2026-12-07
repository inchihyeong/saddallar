import { isMobile } from "react-device-detect";
import OrdersDesktop from "./ui/OrdersDesktop";
import OrdersMobile from "./ui/OrdersMobile";

export default function Orders() {
  return isMobile ? <OrdersMobile /> : <OrdersDesktop />;
}
