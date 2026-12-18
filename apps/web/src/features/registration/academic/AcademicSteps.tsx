import { useId, useState, type ComponentProps, type FormEvent } from "react";
import type { RegistrationState } from "../api";
import {
  ActionRow,
  PrimaryAction,
  RegistrationFrame,
  StepHeading,
} from "../ui/RegistrationUi";
import type { AcademicGroupInput, InstitutionCatalog } from "./api";
import type { AcademicIssue, IssueAction } from "./integration";
import {
  makeConsentAcceptances,
  type ConsentDocuments,
  type SaveAccount,
  type UniversityAccount,
} from "./universityAccountApi";
import "./academic.css";

type FrameProps = ComponentProps<typeof RegistrationFrame>;
interface CommonProps {
  registration: RegistrationState;
  contextKey?: string | number;
  loading?: boolean;
  submitting: boolean;
  pendingPrevious?: boolean;
  frameProps?: Omit<FrameProps, "children" | "footer">;
  issue?: AcademicIssue;
  onResolve: (action: IssueAction) => void;
  onBack?: () => void;
  onPrevious?: () => void;
  backLabel?: string;
  onFeedback?: () => void;
  onContinueSaved: () => void;
}

function formKey(props: CommonProps) {
  const { user_id, registration_session_id } = props.registration;
  return [user_id, registration_session_id, props.contextKey].join(":");
}

function Back({
  onBack,
  submitting,
  backLabel = "← Назад",
}: Pick<CommonProps, "onBack" | "submitting" | "backLabel">) {
  if (!onBack) return null;
  return (
    <button
      className="academic-back"
      type="button"
      disabled={submitting}
      onClick={onBack}
    >
      {backLabel}
    </button>
  );
}

function issueLabel(action: IssueAction) {
  if (action === "reauthenticate") return "Войти заново";
  if (action === "recover") return "Восстановить состояние";
  return "Повторить";
}

function StatusStep({
  props,
  step,
  loadingText,
  fallback,
}: {
  props: CommonProps;
  step: number;
  loadingText: string;
  fallback: string;
}) {
  const issue = props.issue;
  const action = issue?.action ?? "reload";
  return (
    <RegistrationFrame
      {...props.frameProps}
      footer={
        <ActionRow
          onPrevious={
            action === "reauthenticate" ? undefined : props.onPrevious
          }
          disabled={props.loading || props.submitting}
        >
          <PrimaryAction
            busy={props.loading || props.submitting}
            onClick={() => props.onResolve(action)}
          >
            {props.loading ? loadingText : issueLabel(action)}
          </PrimaryAction>
        </ActionRow>
      }
    >
      <div className="academic-form">
        {!props.loading && action !== "reauthenticate" && (
          <Back
            onBack={props.onBack}
            submitting={props.submitting}
            backLabel={props.backLabel}
          />
        )}
        <StepHeading step={step}>{loadingText}</StepHeading>
        {props.loading ? (
          <p role="status" aria-busy="true">
            {loadingText}
          </p>
        ) : (
          <p className="reg-error" role="alert">
            {issue?.message ?? fallback}
          </p>
        )}
      </div>
    </RegistrationFrame>
  );
}

function InlineIssue({ issue }: { issue?: AcademicIssue }) {
  if (!issue) return null;
  return (
    <p className="reg-error" role="alert">
      {issue.message}
    </p>
  );
}

export interface AcademicGroupStepProps extends CommonProps {
  catalog?: InstitutionCatalog;
  initialGroup?: string;
  editingGroup?: boolean;
  onEdit?: (group: string) => void;
  onSubmit: (input: AcademicGroupInput) => void;
}

export function AcademicGroupStep(props: AcademicGroupStepProps) {
  const saved = props.registration.academic_group;
  const institution = props.catalog?.institutions.find(
    (item) => item.id === "ranepa",
  );
  if (
    props.loading ||
    (props.issue && props.issue.action !== "edit") ||
    (!saved && !institution)
  ) {
    return (
      <StatusStep
        props={props}
        step={2}
        loadingText="Загрузка данных группы…"
        fallback="РАНХиГС сейчас недоступна. Обновите список вузов."
      />
    );
  }
  return <GroupForm key={formKey(props)} {...props} />;
}

function GroupForm({
  registration,
  catalog,
  initialGroup = "",
  editingGroup = false,
  pendingPrevious = false,
  onPrevious,
  onEdit,
  submitting,
  frameProps,
  issue,
  onSubmit,
  onBack,
  backLabel,
  onFeedback,
  onContinueSaved,
}: AcademicGroupStepProps) {
  const id = useId();
  const saved = editingGroup ? null : registration.academic_group;
  const institution = catalog?.institutions.find(
    (item) => item.id === "ranepa",
  );
  const [group, setGroup] = useState(initialGroup);
  const [touched, setTouched] = useState(false);
  const [edited, setEdited] = useState(false);
  const empty = !group.trim();
  let fieldError: string | undefined;
  if (!saved && empty && touched) fieldError = "Введите код группы";
  else if (issue?.field === "group" && !edited && !submitting) {
    fieldError = issue.message;
  }
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting || pendingPrevious) return;
    if (saved) {
      onContinueSaved();
      return;
    }
    if (!institution || empty) return;
    setEdited(false);
    onFeedback?.();
    onSubmit({ institution_id: institution.id, group_code: group });
  };
  return (
    <RegistrationFrame
      {...frameProps}
      footer={
        <ActionRow
          onPrevious={onPrevious}
          disabled={submitting || pendingPrevious}
        >
          <PrimaryAction
            form={id}
            busy={submitting || pendingPrevious}
            disabled={!saved && empty}
          >
            Продолжить
          </PrimaryAction>
        </ActionRow>
      }
    >
      <form className="academic-form" id={id} onSubmit={submit} noValidate>
        <Back onBack={onBack} submitting={submitting} backLabel={backLabel} />
        <StepHeading step={2}>Выберите вуз и укажите группу</StepHeading>
        <div className="reg-field academic-select">
          <select
            aria-label="Вуз"
            value={saved?.institution_id ?? institution?.id ?? ""}
            disabled
          >
            <option value={saved?.institution_id ?? institution?.id ?? ""}>
              {institution?.name ?? "РАНХиГС"}
            </option>
          </select>
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="m7 10 5 5 5-5" />
          </svg>
        </div>
        <div className="reg-field academic-field">
          <input
            aria-label="Код группы"
            aria-invalid={!!fieldError}
            aria-describedby={fieldError ? id + "-group-error" : id + "-hint"}
            autoComplete="off"
            enterKeyHint="go"
            placeholder="Код группы из ЛК"
            value={saved?.group_code ?? group}
            readOnly={!!saved}
            disabled={submitting}
            onBlur={() => setTouched(true)}
            onChange={(event) => {
              setGroup(event.target.value);
              onEdit?.(event.target.value);
              setEdited(true);
            }}
          />
        </div>
        <p id={id + "-hint"} className="reg-sr-only">
          {saved
            ? "Код группы сохранён. Изменение группы сейчас недоступно."
            : "Нужен уникальный код из ЛК, а не название учебной группы."}
        </p>
        {fieldError && (
          <p id={id + "-group-error"} className="reg-error" role="alert">
            {fieldError}
          </p>
        )}
        {!issue?.field && !submitting && <InlineIssue issue={issue} />}
      </form>
    </RegistrationFrame>
  );
}

export type AccountFormInput = Pick<
  SaveAccount,
  "login" | "password" | "consents"
>;

export interface UniversityAccountStepProps extends CommonProps {
  documents?: ConsentDocuments;
  account?: UniversityAccount;
  draftEntry?: boolean;
  onSubmit: (input: AccountFormInput) => void;
  onRemove: () => void;
}

export function UniversityAccountStep(props: UniversityAccountStepProps) {
  if (
    props.pendingPrevious ||
    (props.draftEntry && props.account && props.documents && !props.issue)
  ) {
    return <AccountForm key={formKey(props)} {...props} />;
  }
  if (
    props.loading ||
    (props.issue && props.issue.action !== "edit") ||
    !props.account ||
    !props.documents
  ) {
    return (
      <StatusStep
        props={props}
        step={3}
        loadingText="Загрузка данных личного кабинета…"
        fallback="Не удалось загрузить состояние и документы согласий."
      />
    );
  }
  const key = [
    formKey(props),
    props.account.revision,
    ...props.documents.documents.map(
      (doc) => doc.purpose + ":" + doc.version + ":" + doc.document_sha256,
    ),
  ].join("|");
  return (
    <AccountForm
      key={key}
      {...props}
      account={props.account}
      documents={props.documents}
    />
  );
}

function consentLabel(status: UniversityAccount["storage_consent_status"]) {
  if (status === "accepted") return "Принято";
  if (status === "withdrawn") return "Отозвано";
  return "Требуется";
}

function accountStatusText(account: UniversityAccount) {
  if (account.credentials_status === "not_saved") {
    return "Реквизиты не сохранены.";
  }
  if (account.verification_status === "verified") {
    return "Университетский аккаунт подтверждён.";
  }
  return "Реквизиты сохранены. Вход в ЛК не подтверждён.";
}

function AccountForm({
  registration,
  account,
  documents,
  submitting,
  frameProps,
  issue,
  onSubmit,
  onRemove,
  onBack,
  onPrevious,
  pendingPrevious = false,
  backLabel,
  onFeedback,
  onContinueSaved,
}: UniversityAccountStepProps) {
  const id = useId();
  const canContinue =
    (registration.next_step === "bot_connection" ||
      registration.next_step === "preparation" ||
      registration.next_step === "completed") &&
    account?.credentials_status === "saved" &&
    account.storage_consent_status === "accepted" &&
    account.access_consent_status === "accepted";
  const [editing, setEditing] = useState(!canContinue);
  const [login, setLogin] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [processing, setProcessing] = useState(false);
  const [access, setAccess] = useState(false);
  const [confirmRemove, setConfirmRemove] = useState(false);
  const showForm = editing || !canContinue;
  const ready = !!login.trim() && !!password && processing && access;
  const clearSecret = () => {
    setPassword("");
    setVisible(false);
  };
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (
      submitting ||
      confirmRemove ||
      pendingPrevious ||
      !account ||
      !documents
    )
      return;
    if (!showForm && canContinue) {
      onContinueSaved();
      return;
    }
    if (!ready) return;
    const consents = makeConsentAcceptances(documents, {
      university_account_storage: processing,
      university_account_access: access,
    });
    clearSecret();
    onFeedback?.();
    onSubmit({ login, password, consents });
  };
  const action = issue ? "Повторить" : "Продолжить";
  return (
    <RegistrationFrame
      {...frameProps}
      footer={
        <ActionRow
          onPrevious={
            onPrevious &&
            (() => {
              clearSecret();
              onPrevious();
            })
          }
          disabled={submitting || confirmRemove || pendingPrevious}
        >
          <PrimaryAction
            form={id}
            disabled={confirmRemove || (showForm && !ready)}
            busy={submitting || pendingPrevious}
          >
            {action}
          </PrimaryAction>
        </ActionRow>
      }
    >
      <form
        className="academic-form"
        id={id}
        onSubmit={submit}
        autoComplete="off"
        noValidate
      >
        <Back
          submitting={submitting}
          backLabel={backLabel}
          onBack={
            onBack
              ? () => {
                  clearSecret();
                  onBack();
                }
              : undefined
          }
        />
        <StepHeading step={3}>
          Введите данные личного кабинета РАНХиГС
        </StepHeading>
        {import.meta.env.MODE !== "production" &&
          documents?.documents.some((d) => d.synthetic) && (
            <p className="academic-note">
              Тестовый режим. Не вводите реальные реквизиты.
            </p>
          )}
        {account &&
          (account.credentials_status === "saved" || account.revision > 0) && (
            <div className="academic-status" role="status">
              <p>{accountStatusText(account)}</p>
              <p>
                Обработка данных: {consentLabel(account.storage_consent_status)}
              </p>
              <p>Доступ к ЛК: {consentLabel(account.access_consent_status)}</p>
              {!showForm && account.credentials_status === "saved" && (
                <button
                  type="button"
                  className="reg-text-action"
                  disabled={submitting || confirmRemove}
                  onClick={() => setEditing(true)}
                >
                  Заменить реквизиты
                </button>
              )}
            </div>
          )}
        {showForm && (
          <>
            <div className="reg-field academic-field">
              <input
                aria-label="Логин ЛК/СДО"
                placeholder="Логин ЛК/СДО"
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={login}
                disabled={submitting || confirmRemove}
                onChange={(event) => setLogin(event.target.value)}
              />
            </div>
            <div className="reg-field academic-field">
              <input
                aria-label="Пароль ЛК/СДО"
                placeholder="Пароль ЛК/СДО"
                type={visible ? "text" : "password"}
                autoComplete="off"
                autoCapitalize="none"
                spellCheck={false}
                value={password}
                disabled={submitting || confirmRemove}
                onChange={(event) => setPassword(event.target.value)}
              />
              <button
                className="reg-clear"
                type="button"
                aria-label={visible ? "Скрыть пароль" : "Показать пароль"}
                disabled={submitting || confirmRemove}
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
              {documents?.documents.map((doc) => {
                const storage = doc.purpose === "university_account_storage";
                return (
                  <div className="academic-consent-row" key={doc.purpose}>
                    <label>
                      <input
                        type="checkbox"
                        checked={storage ? processing : access}
                        disabled={submitting || confirmRemove}
                        onChange={(event) =>
                          (storage ? setProcessing : setAccess)(
                            event.target.checked,
                          )
                        }
                      />
                      <span>
                        <strong>
                          {storage
                            ? "Согласен на хранение и обработку данных"
                            : "Разрешаю доступ к личному кабинету"}
                        </strong>
                      </span>
                    </label>
                    <details>
                      <summary
                        aria-label={
                          storage
                            ? "Условия хранения данных"
                            : "Условия доступа к ЛК"
                        }
                      >
                        ⓘ
                      </summary>
                      <p className="academic-document">{doc.text}</p>
                    </details>
                  </div>
                );
              })}
            </div>
          </>
        )}
        {account?.credentials_status === "saved" &&
          (confirmRemove ? (
            <div className="academic-status">
              <p>Удалить реквизиты и отозвать оба согласия?</p>
              <button
                type="button"
                className="reg-text-action"
                disabled={submitting}
                onClick={() => {
                  clearSecret();
                  setConfirmRemove(false);
                  onRemove();
                }}
              >
                Подтвердить удаление
              </button>
              <button
                type="button"
                className="reg-text-action"
                disabled={submitting}
                onClick={() => setConfirmRemove(false)}
              >
                Отмена
              </button>
            </div>
          ) : (
            <button
              type="button"
              className="reg-text-action"
              disabled={submitting}
              onClick={() => {
                clearSecret();
                setConfirmRemove(true);
              }}
            >
              Удалить реквизиты
            </button>
          ))}
        {!submitting && <InlineIssue issue={issue} />}
      </form>
    </RegistrationFrame>
  );
}
