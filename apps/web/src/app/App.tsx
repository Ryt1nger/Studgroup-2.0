import { useEffect, useState } from "react";
import { BrowserRouter, Link, Outlet, Route, Routes } from "react-router-dom";
import type { Platform } from "../platform/types";
import { ErrorBoundary } from "../shared/ui/ErrorBoundary";
import { AsyncState } from "../shared/ui/AsyncState";
import { useOnline } from "../shared/network/useOnline";
import { RegistrationApp } from "../features/registration/RegistrationApp";
import {
  RegistrationFrame,
  RegistrationStatus,
} from "../features/registration/ui/RegistrationUi";
import { getApiBase } from "../shared/config/env";

function Shell() {
  const online = useOnline();
  return (
    <div className="app-shell">
      <header>
        <strong>StudGroup</strong>
        <nav aria-label="Основная навигация">
          <Link to="/">Главная</Link>
        </nav>
      </header>
      {!online && (
        <p role="status">Нет подключения к сети. Проверьте соединение.</p>
      )}
      <main id="main">
        <Outlet />
      </main>
    </div>
  );
}

function Foundation({ platform }: { platform: Platform }) {
  const [status, setStatus] = useState<"loading" | "ready" | "degraded">(
    "loading",
  );
  useEffect(() => {
    let active = true;
    void platform.ready.then((value) => {
      if (active) setStatus(value);
    });
    return () => {
      active = false;
    };
  }, [platform]);
  return (
    <section>
      <h1>StudGroup 2.0</h1>
      {status === "loading" && (
        <AsyncState
          state={{ kind: "loading" }}
          onRetry={() => window.location.reload()}
        >
          {() => null}
        </AsyncState>
      )}
      {status === "degraded" && (
        <AsyncState
          state={{ kind: "error" }}
          onRetry={() => window.location.reload()}
        >
          {() => null}
        </AsyncState>
      )}
    </section>
  );
}

function NotFound() {
  return (
    <section>
      <h1>Страница не найдена</h1>
      <Link to="/">На главную</Link>
    </section>
  );
}

function ConfiguredApp({ platform }: { platform: Platform }) {
  getApiBase();
  return (
    <BrowserRouter>
      <Routes>
        {platform.kind === "telegram" && (
          <Route
            index
            element={
              import.meta.env.MODE === "registration-test" ||
              import.meta.env.MODE === "registration-pilot" ? (
                <RegistrationApp platform={platform} />
              ) : (
                <RegistrationFrame>
                  <RegistrationStatus kind="error">
                    Регистрация пока недоступна.
                  </RegistrationStatus>
                </RegistrationFrame>
              )
            }
          />
        )}
        <Route element={<Shell />}>
          {platform.kind === "browser" && (
            <Route index element={<Foundation platform={platform} />} />
          )}
          <Route path="*" element={<NotFound />} />
        </Route>
      </Routes>
    </BrowserRouter>
  );
}

export function App({ platform }: { platform: Platform }) {
  return (
    <ErrorBoundary>
      <ConfiguredApp platform={platform} />
    </ErrorBoundary>
  );
}
