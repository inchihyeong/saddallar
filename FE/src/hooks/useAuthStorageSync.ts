import { useEffect } from "react";
import { useAuthStore } from "../store/authStore";

export const useAuthStorageSync = () => {
  useEffect(() => {
    const storageKey = useAuthStore.persist.getOptions().name;

    const handleStorage = (event: StorageEvent) => {
      if (event.storageArea !== localStorage) {
        return;
      }
      if (event.key !== null && event.key !== storageKey) {
        return;
      }

      if (event.key === null || event.newValue === null) {
        useAuthStore.getState().logout();
        return;
      }

      useAuthStore.persist.rehydrate();
    };

    window.addEventListener("storage", handleStorage);

    return () => {
      window.removeEventListener("storage", handleStorage);
    };
  }, []);
};
