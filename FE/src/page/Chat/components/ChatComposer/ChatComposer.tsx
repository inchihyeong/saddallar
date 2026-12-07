import type { FormEvent, KeyboardEvent } from "react";
import { LoaderCircle, SendHorizontal } from "lucide-react";
import ComposerActionMenu from "./ComposerActionMenu";
import style from "./ChatComposer.module.css";

interface ChatComposerProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  placeholder: string;
  disabled?: boolean;
  isSubmitting?: boolean;
  maxLength?: number;
  className?: string;
}

export default function ChatComposer({
  value,
  onChange,
  onSubmit,
  placeholder,
  disabled = false,
  isSubmitting = false,
  maxLength,
  className = "",
}: ChatComposerProps) {
  const canSubmit = !disabled && !isSubmitting && value.trim() !== "";

  const submit = () => {
    if (canSubmit) {
      onSubmit();
    }
  };

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    submit();
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLInputElement>) => {
    if (event.key !== "Enter" || event.nativeEvent.isComposing) {
      return;
    }

    event.preventDefault();
    submit();
  };

  return (
    <form className={`${style.composer} ${className}`} onSubmit={handleSubmit}>
      <ComposerActionMenu
        value={value}
        onChange={onChange}
        disabled={disabled || isSubmitting}
        triggerClassName={style.icon}
        maxLength={maxLength}
      />
      <span className={style.divider} />
      <input
        className={style.input}
        value={value}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        aria-label={placeholder}
        disabled={disabled}
        readOnly={isSubmitting}
        maxLength={maxLength}
      />
      <button
        type="submit"
        className={style.send}
        aria-label="전송"
        aria-busy={isSubmitting}
        disabled={!canSubmit}
      >
        {isSubmitting ? (
          <LoaderCircle className={style.spinner} size={20} />
        ) : (
          <SendHorizontal size={20} />
        )}
      </button>
    </form>
  );
}
