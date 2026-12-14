import { useId, useState, type FormEvent } from "react";
import {
  NameField,
  PrimaryAction,
  RegistrationFrame,
  StepHeading,
} from "./ui/RegistrationUi";

// View state only. It is not a backend DTO or proof of authorization.
export interface NameStepProps {
  initialName: string;
  submitting: boolean;
  error?: string;
  onSubmit: (name: string) => void;
  onEdit?: (name: string) => void;
  onFeedback?: () => void;
}

export function NameStep({
  initialName,
  submitting,
  error,
  onSubmit,
  onEdit,
  onFeedback,
}: NameStepProps) {
  const formId = useId();
  const [name, setName] = useState(initialName);
  const [validation, setValidation] = useState<string>();
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (submitting) return;
    if (!name.trim()) {
      setValidation("Введите имя");
      return;
    }
    onFeedback?.();
    onSubmit(name.trim());
  };
  return (
    <RegistrationFrame
      intro
      stepKey={1}
      footer={
        <PrimaryAction form={formId} busy={submitting} disabled={!name.trim()}>
          {submitting ? "Сохранение…" : "Продолжить"}
        </PrimaryAction>
      }
    >
      <form id={formId} onSubmit={submit} noValidate>
        <StepHeading step={1}>Как к вам обращаться в приложении</StepHeading>
        <NameField
          value={name}
          disabled={submitting}
          error={validation || error}
          onFeedback={onFeedback}
          onChange={(value) => {
            setName(value);
            onEdit?.(value);
            setValidation(undefined);
          }}
        />
      </form>
    </RegistrationFrame>
  );
}
