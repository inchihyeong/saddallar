import { useAuthStore } from "../store/authStore";
import { isTokenExpired } from "../utils/jwt";

export const useIsAuthenticated = () => {
  const accessToken = useAuthStore((state) => state.accessToken);

  return accessToken !== null && !isTokenExpired(accessToken);
};
