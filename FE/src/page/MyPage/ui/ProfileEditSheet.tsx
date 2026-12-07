import { CircleUserRound } from "lucide-react";
import BottomSheet from "../../../mobile/components/BottomSheet/BottomSheet";
import { useToast } from "../../../mobile/components/Toast/ToastContext";
import { useProfileEdit } from "../hook/useProfileEdit";
import type { UserProfile } from "../api/userApi";
import style from "../css/MyPage.mobile.module.css";

interface Props {
  initial: { name: string; profileImg: string };
  onUpdated: (profile: UserProfile) => void;
  onClose: () => void;
}

/**
 * 프로필 수정 — 모바일은 바텀 시트.
 *
 * <p>폼 로직은 데스크톱 다이얼로그와 같은 {@link useProfileEdit} 를 그대로 쓴다.
 * 달라지는 건 껍데기뿐이다.</p>
 */
export default function ProfileEditSheet({ initial, onUpdated, onClose }: Props) {
  const { showToast } = useToast();
  const { name, error, isSubmitting, changeName, submit, nameMaxLength } = useProfileEdit({
    initialName: initial.name,
    onUpdated: (profile) => {
      onUpdated(profile);
      showToast("프로필을 저장했어요.", { tone: "success" });
    },
    onClose,
  });

  return (
    <BottomSheet
      open
      title="프로필 수정"
      onClose={onClose}
      footer={
        <>
          <button type="button" className={style.sheetGhostButton} onClick={onClose} disabled={isSubmitting}>
            취소
          </button>
          <button type="button" className={style.sheetPrimaryButton} onClick={() => void submit()} disabled={isSubmitting}>
            {isSubmitting ? "저장 중…" : "저장"}
          </button>
        </>
      }
    >
      {/* 이미지는 고칠 수 없지만, 누구의 프로필을 고치는 중인지 보여 준다. */}
      <div className={style.sheetPreview}>
        {initial.profileImg
          ? <img className={style.sheetAvatar} src={initial.profileImg} alt="" referrerPolicy="no-referrer" />
          : <CircleUserRound className={style.sheetAvatarFallback} size={64} strokeWidth={1} aria-hidden="true" />}
        <p>프로필 이미지는 로그인한 계정의 사진을 그대로 사용해요.</p>
      </div>

      <label className={style.sheetField}>
        <span>이름</span>
        <input
          type="text"
          value={name}
          maxLength={nameMaxLength}
          autoComplete="name"
          enterKeyHint="done"
          placeholder="이름을 입력해주세요"
          onChange={(event) => changeName(event.target.value)}
        />
      </label>

      {error && <p className={style.sheetError} role="alert">{error}</p>}
    </BottomSheet>
  );
}
