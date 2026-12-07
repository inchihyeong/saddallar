import { useCallback, useEffect, useState } from "react";
import { getMyProfile, type UserProfile } from "../api/userApi";

const LOAD_FAILED_MESSAGE = "내 정보를 불러오지 못했어요.";

export const useUserProfile = () => {
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);

  const retry = useCallback(() => {
    setIsLoading(true);
    setError("");
    setReloadKey((key) => key + 1);
  }, []);

  useEffect(() => {
    let isStale = false;

    const load = async () => {
      try {
        const data = await getMyProfile();
        if (!isStale) {
          setProfile(data);
        }
      } catch (caught) {
        console.error(caught);
        if (!isStale) {
          setError(LOAD_FAILED_MESSAGE);
        }
      } finally {
        if (!isStale) {
          setIsLoading(false);
        }
      }
    };

    load();

    return () => {
      isStale = true;
    };
  }, [reloadKey]);

  // 수정 응답이 최신 프로필 전체를 담아 오므로 다시 조회하지 않고 그대로 갈아끼운다.
  return { profile, isLoading, error, retry, applyProfile: setProfile };
};
