import { useRef, useState } from "react";
import { ApiError } from "../../../api/apiClient";
import { useAuthStore } from "../../../store/authStore";
import { updateMyProfile, type UserProfile } from "../api/userApi";

const NAME_MAX_LENGTH = 50;

const NAME_REQUIRED_MESSAGE = "이름을 입력해주세요.";
const NAME_TOO_LONG_MESSAGE = `이름은 ${NAME_MAX_LENGTH}자 이하여야 합니다.`;
const UPDATE_FAILED_MESSAGE = "프로필을 수정하지 못했어요. 잠시 후 다시 시도해주세요.";

interface Options {
  /** 지금 이름. 안 바뀌었으면 요청을 보내지 않으려고 들고 있는다. */
  initialName: string;
  onUpdated: (profile: UserProfile) => void;
  onClose: () => void;
}

/**
 * 서버는 @Valid 실패를 전부 "잘못된 요청입니다." 하나로 뭉쳐 내려준다.
 * 어느 칸이 틀렸는지 알려주려면 같은 규칙을 여기서 한 번 더 확인해야 한다.
 */
const validate = (name: string) => {
  if (!name) return NAME_REQUIRED_MESSAGE;
  if (name.length > NAME_MAX_LENGTH) return NAME_TOO_LONG_MESSAGE;
  return "";
};

/**
 * 프로필 수정 — 이름만 고친다.
 *
 * <p>프로필 이미지는 OAuth 제공자에서 받아 온 값을 그대로 쓴다. 직접 바꾸려면
 * 주소를 손으로 넣게 해야 하는데, 파일을 올릴 곳이 없는 상태에서 그건 쓸 만한
 * 방법이 아니다. 업로드 엔드포인트가 생기면 그때 붙인다.</p>
 */
export const useProfileEdit = ({ initialName, onUpdated, onClose }: Options) => {
  const updateUser = useAuthStore((state) => state.updateUser);
  const [name, setName] = useState(initialName);
  const [error, setError] = useState("");
  const [isSubmitting, setIsSubmitting] = useState(false);
  const submitting = useRef(false);

  const changeName = (value: string) => {
    setName(value);
    setError("");
  };

  const submit = async () => {
    if (submitting.current) return;

    const trimmedName = name.trim();

    const message = validate(trimmedName);
    if (message) {
      setError(message);
      return;
    }

    // 빈 PATCH 는 서버가 400 으로 막는다. 고친 게 없으면 요청 없이 그냥 닫는다.
    if (trimmedName === initialName.trim()) {
      onClose();
      return;
    }

    submitting.current = true;
    setIsSubmitting(true);
    setError("");

    try {
      // PATCH 다 — 보내지 않은 profileImg 는 서버가 건드리지 않는다.
      const updated = await updateMyProfile({ name: trimmedName });
      onUpdated(updated);
      // 사이드바 등 authStore 를 보는 화면도 같이 갱신한다.
      updateUser({ name: updated.name });
      onClose();
    } catch (caught) {
      console.error(caught);
      setError(caught instanceof ApiError ? caught.message : UPDATE_FAILED_MESSAGE);
    } finally {
      submitting.current = false;
      setIsSubmitting(false);
    }
  };

  return {
    name,
    error,
    isSubmitting,
    changeName,
    submit,
    nameMaxLength: NAME_MAX_LENGTH,
  };
};
