import { Component, type ReactNode } from "react";

export class ErrorBoundary extends Component<
  { children: ReactNode },
  { failed: boolean }
> {
  override state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  override render() {
    if (this.state.failed) {
      return (
        <main className="app-shell">
          <h1>Не удалось открыть приложение</h1>
          <button onClick={() => window.location.reload()}>Повторить</button>
        </main>
      );
    }
    return this.props.children;
  }
}
