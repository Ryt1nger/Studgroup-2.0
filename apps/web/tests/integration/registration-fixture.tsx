// Only served by Vite dev during test; never imported into the production entry.
import { useState } from "react";
import { createRoot } from "react-dom/client";
import { NameStep } from "../../src/features/registration/NameStep";
import { LivingMatter } from "../../src/features/registration/ui/LivingMatter";
import {
  RegistrationFrame,
  RegistrationStatus,
  TextAction,
} from "../../src/features/registration/ui/RegistrationUi";
import { bindBrowserViewport } from "../../src/platform/browser/viewport";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const dispose = bindBrowserViewport(window, document.documentElement);
window.addEventListener("pagehide", dispose, { once: true });

function Fixture() {
  const params = new URLSearchParams(location.search);
  const [state, setState] = useState<"name" | "loading" | "success" | "error">(
    params.has("matter") ? "loading" : "name",
  );
  const [saved, setSaved] = useState(params.has("restored") ? "Тест" : "");
  if (state === "loading" && params.has("matter")) {
    return (
      <RegistrationFrame>
        <RegistrationStatus kind="loading">
          <LivingMatter />
        </RegistrationStatus>
        <TextAction onClick={() => setState("name")}>Назад</TextAction>
      </RegistrationFrame>
    );
  }
  if (state === "success") {
    return (
      <RegistrationFrame>
        <RegistrationStatus kind="success">Сохранено</RegistrationStatus>
      </RegistrationFrame>
    );
  }
  return (
    <NameStep
      initialName={saved}
      submitting={state === "loading"}
      error={state === "error" ? "Не удалось сохранить имя" : undefined}
      onSubmit={(name) => {
        setSaved(name);
        setState("loading");
        window.setTimeout(
          () => setState(params.has("error") ? "error" : "success"),
          350,
        );
      }}
    />
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(<Fixture />);
