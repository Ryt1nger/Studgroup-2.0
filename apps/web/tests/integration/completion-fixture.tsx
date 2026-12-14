import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  CompletionView,
  type CompletionState,
} from "../../src/features/registration/completion/CompletionView";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const scenarios: Record<string, CompletionState> = {
  install: { kind: "install" },
  opening: { kind: "install", opening: true },
  "open-error": { kind: "install", openError: true },
  membership: { kind: "membership" },
  checking: { kind: "checking", path: "install" },
  "member-check": { kind: "checking", path: "membership" },
  permissions: {
    kind: "check-error",
    path: "install",
    reason: "permissions",
  },
  network: { kind: "check-error", path: "install", reason: "network" },
  missing: { kind: "check-error", path: "install", reason: "not-found" },
  "not-member": {
    kind: "check-error",
    path: "membership",
    reason: "not-member",
  },
  "confirm-chat": {
    kind: "confirm-chat",
    chatTitle: "Бизнес-информатика • Учебная группа",
  },
  "confirm-error": {
    kind: "confirm-chat",
    chatTitle: "Бизнес-информатика • Учебная группа",
    error: true,
  },
  "long-title": {
    kind: "confirm-chat",
    chatTitle: "Учебная группа " + "Название".repeat(12) + " <тест>",
  },
  "empty-title": { kind: "confirm-chat", chatTitle: " " },
  expired: { kind: "attempt-expired" },
  "expired-error": { kind: "attempt-expired", error: true },
  waiting: { kind: "waiting-for-participant" },
  "waiting-error": { kind: "waiting-for-participant", error: true },
  connected: { kind: "connected", path: "install" },
  "member-confirmed": { kind: "connected", path: "membership" },
  preparing: {
    kind: "preparing",
    tasks: ["done", "running", "pending", "pending"],
  },
  "all-tasks": {
    kind: "preparing",
    tasks: ["done", "done", "done", "done"],
  },
  "prep-error": {
    kind: "preparing",
    tasks: ["done", "error", "pending", "pending"],
    failed: true,
  },
  ready: { kind: "ready" },
};

function Fixture() {
  const params = new URLSearchParams(location.search);
  const scenario = params.get("state") ?? "install";
  const [action, setAction] = useState("");
  const [state, setState] = useState<CompletionState>(
    (Object.hasOwn(scenarios, scenario) && scenarios[scenario]) || {
      kind: "install",
    },
  );
  // Browser tests deliver explicit synthetic snapshots, never a timer or API.
  useEffect(() => {
    const change = (event: Event) => {
      if (!(event instanceof CustomEvent)) return;
      const name: unknown = event.detail;
      if (typeof name !== "string" || !Object.hasOwn(scenarios, name)) return;
      const next = scenarios[name];
      if (next) setState(next);
    };
    window.addEventListener("completion-scenario", change);
    return () => window.removeEventListener("completion-scenario", change);
  }, []);
  return (
    <div data-testid="completion-fixture" data-action={action}>
      <CompletionView
        state={state}
        onOpenTelegram={() => setAction("telegram")}
        onCheck={() => {
          setAction("check");
          setState({
            kind: "checking",
            path:
              state.kind === "membership" ||
              (state.kind === "check-error" && state.path === "membership")
                ? "membership"
                : "install",
          });
        }}
        onConfirmChat={() => {
          setAction("confirm-chat");
          if (state.kind === "confirm-chat") {
            setState({ ...state, pending: "confirm", error: false });
          }
        }}
        onCancelChat={() => {
          setAction("cancel-chat");
          if (state.kind === "confirm-chat") {
            setState({ ...state, pending: "cancel", error: false });
          }
        }}
        onRestartConnection={() => {
          setAction("restart");
          setState({ kind: "attempt-expired", restarting: true });
        }}
        onRefreshConnection={() => {
          setAction("refresh");
          setState({ kind: "waiting-for-participant", refreshing: true });
        }}
        onContinue={() => setAction("continue")}
        onRetryPreparation={() => setAction("retry")}
        onEnterApp={() => setAction("enter")}
      />
    </div>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(<Fixture />);
