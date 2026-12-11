import { NameStep } from "./NameStep";
import { LivingMatter } from "./ui/LivingMatter";
import {
  RegistrationFrame,
  RegistrationStatus,
  TextAction,
} from "./ui/RegistrationUi";

// Presentation model only. The future API controller supplies confirmed state.
// contextKey is an ephemeral render key, never a credential or session token.
export type IdentityViewState =
  | { kind: "loading" }
  | { kind: "auth-error"; message: string; retryable?: boolean }
  | {
      kind: "name";
      contextKey: number;
      initialName: string;
      submitting: boolean;
      error?: string;
    }
  | { kind: "saved" };

export function IdentityView({
  state,
  onSubmit,
  onEdit,
  onRetry,
  onFeedback,
  onLogout,
}: {
  state: IdentityViewState;
  onSubmit: (name: string) => void;
  onEdit?: (name: string) => void;
  onRetry: () => void;
  onFeedback?: () => void;
  onLogout?: () => void;
}) {
  switch (state.kind) {
    case "loading":
      return (
        <RegistrationFrame>
          <RegistrationStatus kind="loading">
            <LivingMatter />
            <span className="reg-sr-only">Загрузка…</span>
          </RegistrationStatus>
        </RegistrationFrame>
      );
    case "auth-error":
      return (
        <RegistrationFrame>
          <RegistrationStatus kind="error">{state.message}</RegistrationStatus>
          {state.retryable !== false && (
            <TextAction onClick={onRetry}>Повторить</TextAction>
          )}
        </RegistrationFrame>
      );
    case "name":
      return (
        <NameStep
          key={state.contextKey}
          initialName={state.initialName}
          submitting={state.submitting}
          error={state.error}
          onSubmit={onSubmit}
          onEdit={onEdit}
          onFeedback={onFeedback}
        />
      );
    case "saved":
      return (
        <RegistrationFrame>
          <RegistrationStatus kind="success">Сохранено</RegistrationStatus>
          {onLogout && <TextAction onClick={onLogout}>Выйти</TextAction>}
        </RegistrationFrame>
      );
  }
}
