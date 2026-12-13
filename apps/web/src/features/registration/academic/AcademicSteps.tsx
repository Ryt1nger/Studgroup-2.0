import { useId, useState, type ComponentProps, type FormEvent } from "react";
import {
  PrimaryAction,
  RegistrationFrame,
  StepHeading,
} from "../ui/RegistrationUi";
import "./academic.css";

// Presentation-only inputs, not transport DTOs. Parent owns session and writes.
type FrameProps = ComponentProps<typeof RegistrationFrame>;

interface CommonProps {
  submitting: boolean;
  frameProps?: Omit<FrameProps, "children" | "footer">;
  onBack?: () => void;
  onLogout?: () => void;
  onFeedback?: () => void;
}

export interface AcademicGroupStepProps extends CommonProps {
  initialGroup: string;
  institutionName?: string;
  onEdit?: (group: string) => void;
  error?: "invalid-group" | "unavailable";
  onSubmit: (group: string) => void;
}

export function AcademicGroupStep({
  initialGroup,
  institutionName = "РАНХиГС",
  onEdit,
  submitting,
  frameProps,
  error,
  onSubmit,
  onBack,
  onLogout,
  onFeedback,
}: AcademicGroupStepProps) {
  const id = useId();
  const [group, setGroup] = useState(initialGroup);
  const [touched, setTouched] = useState(false);
  const [edited, setEdited] = useState(false);
  const empty = !group.trim();
  let fieldError: string | undefined;
  if (empty && touched) fieldError = "Введите номер группы";
  else if (error === "invalid-group" && !edited && !submitting) {
    fieldError = "Проверьте номер группы";
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting || empty) return;
    setEdited(false);
    onFeedback?.();
    onSubmit(group);
  };
  return (
    <RegistrationFrame
      {...frameProps}
      footer={
        <PrimaryAction form={id} busy={submitting} disabled={empty}>
          {submitting ? "Проверка…" : "Продолжить"}
        </PrimaryAction>
      }
    >
      <form className="academic-form" id={id} onSubmit={submit} noValidate>
        {(onBack || onLogout) && (
          <button
            className="academic-back"
            type="button"
            disabled={submitting}
            onClick={onBack ?? onLogout}
          >
            {onBack ? "← Назад" : "Выйти"}
          </button>
        )}
        <StepHeading step={2}>Выберите ваш вуз и укажите группу</StepHeading>
        <div className="reg-field academic-select">
          <select aria-label="Вуз" disabled={submitting}>
            <option>{institutionName}</option>
          </select>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="m7 10 5 5 5-5" />
          </svg>
        </div>
        <div className="reg-field academic-field">
          <input
            aria-label="Номер группы"
            aria-invalid={!!fieldError}
            aria-describedby={fieldError ? id + "-group-error" : undefined}
            autoComplete="off"
            enterKeyHint="go"
            placeholder="Номер группы"
            value={group}
            disabled={submitting}
            onBlur={() => setTouched(true)}
            onChange={(event) => {
              setGroup(event.target.value);
              onEdit?.(event.target.value);
              setEdited(true);
            }}
          />
        </div>
        {fieldError && (
          <p id={id + "-group-error"} className="reg-error" role="alert">
            {fieldError}
          </p>
        )}
        {error === "unavailable" && (
          <p className="reg-error" role="alert">
            Не удалось проверить группу. Повторите попытку.
          </p>
        )}
      </form>
    </RegistrationFrame>
  );
}

// These strings must be supplied by the approved legal-copy owner. No default
// legal text, policy URLs, version IDs or consent API are defined here.
export interface AcademicConsentCopy {
  dataProcessing: string;
  accountAccess: string;
}

export interface UniversityAccountStepProps extends CommonProps {
  consentCopy: AcademicConsentCopy;
  initialLogin?: string;
  onEditLogin?: (login: string) => void;
  error?: boolean;
  onDetails?: (kind: "dataProcessing" | "accountAccess") => void;
  onSubmit: (input: {
    login: string;
    password: string;
    dataProcessing: boolean;
    accountAccess: boolean;
  }) => void;
}

export function UniversityAccountStep({
  consentCopy,
  initialLogin = "",
  onEditLogin,
  submitting,
  frameProps,
  error,
  onDetails,
  onSubmit,
  onBack,
  onLogout,
  onFeedback,
}: UniversityAccountStepProps) {
  const id = useId();
  const [login, setLogin] = useState(initialLogin);
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [access, setAccess] = useState(false);
  const accountHint =
    "Введите данные от личного кабинета СДО РАНХиГС, чтобы получать расписание, материалы и уведомления";
  const saveError =
    "Не удалось сохранить данные. Введите пароль ещё раз и повторите попытку.";
  let actionLabel = "Продолжить";
  if (submitting) actionLabel = "Сохранение…";
  else if (error) actionLabel = "Повторить";
  const ready =
    !!login.trim() &&
    !!password &&
    processing &&
    access &&
    !!consentCopy.dataProcessing.trim() &&
    !!consentCopy.accountAccess.trim();
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!ready || submitting) return;
    // Keep the secret only in the mounted form. Re-enter it after any failure.
    setPassword("");
    setVisible(false);
    onFeedback?.();
    onSubmit({
      login,
      password,
      dataProcessing: processing,
      accountAccess: access,
    });
  };
  return (
    <RegistrationFrame
      {...frameProps}
      footer={
        <PrimaryAction form={id} disabled={!ready} busy={submitting}>
          {actionLabel}
        </PrimaryAction>
      }
    >
      <form
        className="academic-form"
        id={id}
        onSubmit={submit}
        autoComplete="off"
        noValidate
      >
        {(onBack || onLogout) && (
          <button
            className="academic-back"
            type="button"
            disabled={submitting}
            onClick={onBack ?? onLogout}
          >
            {onBack ? "← Назад" : "Выйти"}
          </button>
        )}
        <StepHeading step={3}>{accountHint}</StepHeading>
        <div className="reg-field academic-field">
          <input
            aria-label="Логин от СДО"
            placeholder="Логин от СДО"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            value={login}
            disabled={submitting}
            onChange={(event) => {
              setLogin(event.target.value);
              onEditLogin?.(event.target.value);
            }}
          />
        </div>
        <div className="reg-field academic-field">
          <input
            aria-label="Пароль от СДО"
            placeholder="Пароль от СДО"
            type={visible ? "text" : "password"}
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            value={password}
            disabled={submitting}
            onChange={(event) => setPassword(event.target.value)}
          />
          <button
            className="reg-clear"
            type="button"
            aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
            disabled={submitting}
            onClick={() => setVisible((value) => !value)}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7-10-7-10-7Z" />
              <circle cx="12" cy="12" r="3" />
              {!visible && <path d="M3 3l18 18" />}
            </svg>
          </button>
        </div>
        <div className="academic-consents">
          <div className="academic-consent-row">
            <label>
              <input
                type="checkbox"
                checked={processing}
                disabled={submitting}
                onChange={(event) => setProcessing(event.target.checked)}
              />
              <span>{consentCopy.dataProcessing}</span>
            </label>
            {onDetails && (
              <button
                type="button"
                aria-label="Подробнее об обработке данных"
                disabled={submitting}
                onClick={() => onDetails("dataProcessing")}
              >
                ⓘ
              </button>
            )}
          </div>
          <div className="academic-consent-row">
            <label>
              <input
                type="checkbox"
                checked={access}
                disabled={submitting}
                onChange={(event) => setAccess(event.target.checked)}
              />
              <span>{consentCopy.accountAccess}</span>
            </label>
            {onDetails && (
              <button
                type="button"
                aria-label="Подробнее о доступе к ЛК"
                disabled={submitting}
                onClick={() => onDetails("accountAccess")}
              >
                ⓘ
              </button>
            )}
          </div>
        </div>
        {error && !submitting && (
          <p className="reg-error" role="alert">
            {saveError}
          </p>
        )}
      </form>
    </RegistrationFrame>
  );
}
