// Isolated browser harness for Agent 01's integration seam. It uses the
// actual shared transport and completion adapter; Playwright intercepts HTTP.
import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { createApiClient } from "../../src/shared/api/client";
import {
  createCompletionApi,
  type ConnectionState,
} from "../../src/features/registration/completion/api";
import {
  CompletionView,
  type CompletionState,
} from "../../src/features/registration/completion/CompletionView";
import {
  connectionFailure,
  connectionView,
  executeConnectionIntent,
  type ConnectionIntent,
} from "../../src/features/registration/completion/model";
import {
  createPreparationApi,
  preparationView,
  type PreparationProjection,
} from "../../src/features/registration/completion/preparation";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const client = createApiClient(new URL("/api/", location.href));
const context = {
  groupId: "00000000-0000-4000-8000-000000000001",
  sessionId: "00000000-0000-4000-8000-000000000002",
  userId: "00000000-0000-4000-8000-000000000004",
};
const api = createCompletionApi(client, context);
// The production common-state decoder belongs to Agent 01; the test
// harness verifies the wire context in the actual preparation adapter.
const preparationApi = createPreparationApi(client, context, (value) => value);

function Fixture() {
  const snapshot = useRef<ConnectionState | undefined>(undefined);
  const active = useRef<AbortController | undefined>(undefined);
  const [view, setView] = useState<CompletionState>({
    kind: "recovery",
    busy: true,
  });
  const send = useCallback(async (intent: ConnectionIntent) => {
    if (active.current && intent !== "refresh") return;
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    const previous = snapshot.current;
    snapshot.current = undefined;
    setView({ kind: "recovery", busy: true });
    try {
      const result = await executeConnectionIntent(
        api,
        previous,
        intent,
        request.signal,
      );
      if (active.current !== request || request.signal.aborted) return;
      snapshot.current = result;
      setView(connectionView(result, intent === "confirm"));
    } catch (error) {
      if (active.current !== request || request.signal.aborted) return;
      setView(connectionFailure(error));
    } finally {
      if (active.current === request) active.current = undefined;
    }
  }, []);
  useEffect(() => {
    const resume = () => {
      if (!document.hidden) void send("refresh");
    };
    void send("refresh");
    window.addEventListener("online", resume);
    window.addEventListener("pageshow", resume);
    document.addEventListener("visibilitychange", resume);
    return () => {
      active.current?.abort();
      active.current = undefined;
      snapshot.current = undefined;
      window.removeEventListener("online", resume);
      window.removeEventListener("pageshow", resume);
      document.removeEventListener("visibilitychange", resume);
    };
  }, [send]);

  return (
    <CompletionView
      state={view}
      onOpenTelegram={() => void send("open")}
      onCheck={() => void send("check")}
      onConfirmChat={() => void send("confirm")}
      onCancelChat={() => void send("cancel")}
      onRestartConnection={() => void send("restart")}
      onRefreshConnection={() => void send("refresh")}
      onContinue={() => void send("refresh")}
      onRetryPreparation={() => void send("refresh")}
      onEnterApp={() => undefined}
    />
  );
}

function PreparationFixture() {
  const snapshot = useRef<PreparationProjection | undefined>(undefined);
  const active = useRef<AbortController | undefined>(undefined);
  const [view, setView] = useState<CompletionState>({
    kind: "recovery",
    busy: true,
  });
  const read = useCallback(async (complete = false) => {
    if (active.current) return;
    const request = new AbortController();
    active.current = request;
    const previous = snapshot.current;
    snapshot.current = undefined;
    setView({ kind: "recovery", busy: true });
    try {
      if (complete && previous) {
        await preparationApi.complete(previous, request.signal);
      }
      const result = await preparationApi.read(request.signal);
      if (active.current !== request || request.signal.aborted) return;
      snapshot.current = result;
      setView(preparationView(result));
    } catch (error) {
      if (active.current !== request || request.signal.aborted) return;
      setView(connectionFailure(error));
    } finally {
      if (active.current === request) active.current = undefined;
    }
  }, []);
  useEffect(() => {
    void read();
    return () => {
      active.current?.abort();
      active.current = undefined;
    };
  }, [read]);
  return (
    <CompletionView
      state={view}
      onOpenTelegram={() => undefined}
      onCheck={() => void read()}
      onConfirmChat={() => undefined}
      onCancelChat={() => undefined}
      onRestartConnection={() => undefined}
      onRefreshConnection={() => void read()}
      onPrevious={() => setView({ kind: "install" })}
      onContinue={() => void read(true)}
      onRetryPreparation={() => void read()}
      onEnterApp={() => undefined}
    />
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(
  new URLSearchParams(location.search).has("preparation") ? (
    <PreparationFixture />
  ) : (
    <Fixture />
  ),
);
