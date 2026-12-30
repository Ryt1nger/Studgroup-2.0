// Isolated production-mode entry. Playwright intercepts every API request.
import { createRoot } from "react-dom/client";
import { RegistrationApp } from "../../src/features/registration/RegistrationApp";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

createRoot(document.getElementById("root")!).render(
  <RegistrationApp
    platform={{
      kind: "telegram",
      ready: Promise.resolve("ready"),
      getLaunchProof: () => "synthetic",
      openTelegramLink: () => {
        performance.mark("opened");
      },
      dispose: () => {},
    }}
  />,
);
