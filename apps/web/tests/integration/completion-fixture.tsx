import { useState } from "react";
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
  const scenario = new URLSearchParams(location.search).get("state") ?? "install";
  const [action, setAction] = useState("");
  const [state, setState] = useState<CompletionState>(
    scenarios[scenario] ?? { kind: "install" },
  );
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
