import type { ReactNode } from "react";

export type ViewState<T> =
  | { kind: "initial" }
  | { kind: "loading" }
  | { kind: "empty" }
  | { kind: "success"; data: T }
  | { kind: "validation-error"; message: string }
  | { kind: "error" }
  | { kind: "offline" };

export function AsyncState<T>({
  state,
  onRetry,
  children,
}: {
  state: ViewState<T>;
  onRetry: () => void;
  children: (data: T) => ReactNode;
}) {
  switch (state.kind) {
    case "initial":
      return <button onClick={onRetry}>Начать</button>;
    case "loading":
      return (
        <p role="status" aria-busy="true">
          Загрузка…
        </p>
      );
    case "empty":
      return (
        <section>
          <p>Нет данных.</p>
          <button onClick={onRetry}>Обновить</button>
        </section>
      );
    case "success":
      return <>{children(state.data)}</>;
    case "validation-error":
      return (
        <section>
          <p role="alert">{state.message}</p>
          <button onClick={onRetry}>Повторить</button>
        </section>
      );
    case "offline":
      return (
        <section>
          <p role="status">Нет подключения к сети.</p>
          <button onClick={onRetry}>Повторить</button>
        </section>
      );
    case "error":
      return (
        <section>
          <p role="alert">Не удалось загрузить данные.</p>
          <button onClick={onRetry}>Повторить</button>
        </section>
      );
  }
}
