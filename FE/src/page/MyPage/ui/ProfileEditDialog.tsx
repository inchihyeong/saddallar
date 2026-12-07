import { useEffect, useRef } from "react";
import { CircleUserRound, X } from "lucide-react";
import { useDismissOnBackdropClick } from "../../../hooks/useDismissOnBackdropClick";
import { useProfileEdit } from "../hook/useProfileEdit";
import type { UserProfile } from "../api/userApi";
import style from "../css/MyPage.module.css";

interface Props {
  initial: { name: string; profileImg: string };
  onUpdated: (profile: UserProfile) => void;
  onClose: () => void;
}

export default function ProfileEditDialog({ initial, onUpdated, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const { name, error, isSubmitting, changeName, submit, nameMaxLength } = useProfileEdit({
    initialName: initial.name,
    onUpdated,
    onClose,
  });

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);

  useDismissOnBackdropClick(ref, onClose, { enabled: !isSubmitting });

  return (
    <dialog ref={ref} className={style.dialog} onCancel={onClose} aria-labelledby="profile-edit-title">
      <button type="button" className={style.closeButton} onClick={onClose} aria-label="닫기"><X size={22} /></button>
      <h2 id="profile-edit-title">프로필 수정</h2>

      <form
        className={style.form}
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        {/* 이미지는 고칠 수 없지만, 누구의 프로필을 고치는 중인지 보여 준다. */}
        <div className={style.previewRow}>
          {initial.profileImg
            ? <img className={style.profileImage} src={initial.profileImg} alt="" referrerPolicy="no-referrer" />
            : <CircleUserRound className={style.profileIcon} size={80} strokeWidth={1} aria-hidden="true" />}
          <p className={style.previewHint}>프로필 이미지는 로그인한 계정의 사진을 그대로 사용해요.</p>
        </div>

        <label className={style.field}>
          <span>이름</span>
          <input
            type="text"
            value={name}
            maxLength={nameMaxLength}
            autoComplete="name"
            placeholder="이름을 입력해주세요"
            onChange={(event) => changeName(event.target.value)}
          />
        </label>

        {error && <p className={style.formError} role="alert">{error}</p>}

        <div className={style.dialogActions}>
          <button type="button" className={style.outlineButton} onClick={onClose} disabled={isSubmitting}>취소</button>
          <button type="submit" className={style.primaryButton} disabled={isSubmitting}>
            {isSubmitting ? "저장 중…" : "저장"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
