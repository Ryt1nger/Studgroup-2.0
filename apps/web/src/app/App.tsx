import { BrowserRouter } from "react-router-dom";
import type { Platform } from "../platform/types";
import { ErrorBoundary, LaunchError } from "../shared/ui/ErrorBoundary";
import { RegistrationApp } from "../features/registration/RegistrationApp";

export function App({ platform }: { platform: Platform }) {
  return (
    <ErrorBoundary>
      <BrowserRouter>
        {platform.kind === "telegram" ? (
          <RegistrationApp platform={platform} />
        ) : (
          <LaunchError />
        )}
      </BrowserRouter>
    </ErrorBoundary>
  );
}
