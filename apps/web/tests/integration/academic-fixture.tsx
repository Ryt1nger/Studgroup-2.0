// Synthetic component harness. Never imported by the application.
import { useState } from "react";
import { createRoot } from "react-dom/client";
import {
  AcademicGroupStep,
  UniversityAccountStep,
} from "../../src/features/registration/academic/AcademicSteps";
import { bindBrowserViewport } from "../../src/platform/browser/viewport";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const dispose = bindBrowserViewport(window, document.documentElement);
window.addEventListener("pagehide", dispose, { once: true });

function Fixture() {
  const params = new URLSearchParams(location.search);
  const [step, setStep] = useState(params.has("account") ? 3 : 2);
  const [group, setGroup] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [saved, setSaved] = useState(false);
  if (saved) {
    return <p role="status">Реквизиты сохранены. ЛК не подтверждён.</p>;
  }
  if (step === 2) {
    return (
      <AcademicGroupStep
        initialGroup={group}
        submitting={busy}
        error={failed ? "invalid-group" : undefined}
        onBack={() => setGroup("")}
        onSubmit={(value) => {
          setGroup(value);
          setBusy(true);
          window.setTimeout(() => {
            setBusy(false);
            if (value === "invalid") setFailed(true);
            else {
              setFailed(false);
              setStep(3);
            }
          }, 500);
        }}
      />
    );
  }
  return (
    <UniversityAccountStep
      submitting={busy}
      error={failed}
      consentCopy={{
        dataProcessing: "Синтетическое согласие: обработка данных (тест)",
        accountAccess: "Синтетическое согласие: доступ к ЛК (тест)",
      }}
      onBack={() => {
        setFailed(false);
        setStep(2);
      }}
      onDetails={() => {
        // No real policy or external link in the test fixture.
      }}
      onSubmit={() => {
        setBusy(true);
        window.setTimeout(() => {
          setBusy(false);
          if (params.has("error") && !failed) setFailed(true);
          else setSaved(true);
        }, 500);
      }}
    />
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(<Fixture />);
