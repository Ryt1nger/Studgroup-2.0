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
      return <LaunchError />;
    }
    return this.props.children;
  }
}

export function LaunchError() {
  return (
    <main className="app-shell" role="alert">
      <h1>Ошибка. Перезапустите приложение.</h1>
    </main>
  );
}
