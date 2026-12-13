// Synthetic browser host for academic components; never imported by the app.
import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { NameStep } from "../../src/features/registration/NameStep";
import {
  createRegistrationApi,
  type RegistrationState,
} from "../../src/features/registration/api";
import {
  AcademicGroupStep,
  UniversityAccountStep,
  type AccountFormInput,
} from "../../src/features/registration/academic/AcademicSteps";
import type {
  AcademicGroupInput,
  AcademicRequest,
  InstitutionCatalog,
} from "../../src/features/registration/academic/api";
import {
  accountIssue,
  createAcademicIntegration,
  groupIssue,
  type AcademicIssue,
  type IssueAction,
} from "../../src/features/registration/academic/integration";
import type {
  AccountOperation,
  ConsentDocuments,
  UniversityAccount,
} from "../../src/features/registration/academic/universityAccountApi";
import { createApiClient } from "../../src/shared/api/client";
import { bindBrowserViewport } from "../../src/platform/browser/viewport";
import "../../src/shared/ui/tokens.css";
import "../../src/shared/ui/base.css";

const disposeViewport = bindBrowserViewport(window, document.documentElement);
window.addEventListener("pagehide", disposeViewport, { once: true });
const params = new URLSearchParams(location.search);
const catalog: InstitutionCatalog = {
  institutions: [{ id: "ranepa", name: "РАНХиГС" }],
};
const documents: ConsentDocuments = {
  documents: [
    {
      purpose: "university_account_storage",
      version: "lk-storage-test-v1",
      document_sha256: "a".repeat(64),
      text: "Synthetic storage test",
      synthetic: true,
    },
    {
      purpose: "university_account_access",
      version: "lk-access-test-v1",
      document_sha256: "b".repeat(64),
      text: "Synthetic access test",
      synthetic: true,
    },
  ],
};

function emptyAccount(): UniversityAccount {
  return {
    revision: 0,
    credentials_status: "not_saved",
    verification_status: "not_verified",
    storage_consent_status: "required",
    access_consent_status: "required",
  };
}

function initialState(account: boolean): RegistrationState {
  return {
    user_id: crypto.randomUUID(),
    registration_session_id: crypto.randomUUID(),
    display_name: account ? "Synthetic" : null,
    academic_group: account
      ? {
          id: crypto.randomUUID(),
          institution_id: "ranepa",
          group_code: "DEMO-01.2",
        }
      : null,
    next_step: account ? "university_account" : "display_name",
    registration_complete: false,
    access_scope: "registration",
    session_expires_at: new Date(Date.now() + 60_000).toISOString(),
  };
}

let serverState = initialState(params.has("account"));
let serverAccount = emptyAccount();
let lost = false;

function json(value: unknown, status = 200) {
  return new Response(JSON.stringify(value), { status });
}

function fail(status: number, code: string) {
  return json(
    { error: { code, message: "Synthetic", request_id: "test" } },
    status,
  );
}

// No network, no persistence of credentials. This transport only simulates
// canonical DTOs and failures; it is not a backend substitute for acceptance.
const transport: typeof fetch = async (input, init) => {
  await new Promise((resolve) => setTimeout(resolve, 120));
  const path = new URL(String(input)).pathname;
  const method = init?.method;
  const context = new Headers(init?.headers).get("X-Registration-Session-ID");
  if (context !== serverState.registration_session_id) {
    return fail(409, "session_context_mismatch");
  }
  if (path.endsWith("/registration/state")) return json(serverState);
  if (path.endsWith("/registration/profile") && method === "PUT") {
    const body = JSON.parse(String(init?.body)) as { display_name: string };
    serverState = {
      ...serverState,
      display_name: body.display_name,
      next_step: "academic_group",
    };
    return json(serverState);
  }
  if (path.endsWith("/registration/institutions")) return json(catalog);
  if (path.endsWith("/registration/academic-group") && method === "PUT") {
    const body = JSON.parse(String(init?.body)) as AcademicGroupInput;
    if (body.group_code === "invalid") {
      return fail(422, "academic_group_code_invalid");
    }
    serverState = {
      ...serverState,
      academic_group: {
        id: crypto.randomUUID(),
        institution_id: body.institution_id,
        group_code: body.group_code.trim().toUpperCase(),
      },
      next_step: "university_account",
    };
    return json(serverState);
  }
  if (path.endsWith("/university-account/consent")) return json(documents);
  if (path.endsWith("/university-account")) {
    if (method === "PUT") {
      serverAccount = {
        revision: serverAccount.revision + 1,
        credentials_status: "saved",
        verification_status: "not_verified",
        storage_consent_status: "accepted",
        access_consent_status: "accepted",
      };
      serverState = { ...serverState, next_step: "bot_connection" };
      if (params.has("lost") && !lost) {
        lost = true;
        return fail(503, "dependency_unavailable");
      }
    } else if (method === "DELETE") {
      serverAccount = {
        revision: serverAccount.revision + 1,
        credentials_status: "not_saved",
        verification_status: "not_verified",
        storage_consent_status: "withdrawn",
        access_consent_status: "withdrawn",
      };
      serverState = { ...serverState, next_step: "university_account" };
    }
    return json(serverAccount);
  }
  return fail(404, "not_found");
};

const client = createApiClient(new URL("/api/", location.href), transport);
const identity = createRegistrationApi(client);
const api = createAcademicIntegration(client);

function Fixture() {
  const [registration, setRegistration] = useState(serverState);
  const [account, setAccount] = useState(serverAccount);
  const [screen, setScreen] = useState(params.has("account") ? 3 : 1);
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState<AcademicIssue>();
  const [groupDraft, setGroupDraft] = useState("");
  const operation = useRef<AccountOperation | undefined>(undefined);
  const active = useRef<AbortController | undefined>(undefined);

  useEffect(() => {
    const switchContext = () => {
      active.current?.abort();
      api.invalidate();
      operation.current = undefined;
      serverState = initialState(true);
      serverAccount = emptyAccount();
      setRegistration(serverState);
      setAccount(serverAccount);
      setIssue(undefined);
      setBusy(false);
      setGroupDraft("");
      setScreen(3);
    };
    window.addEventListener("synthetic-context-switch", switchContext);
    return () => {
      active.current?.abort();
      api.invalidate();
      window.removeEventListener("synthetic-context-switch", switchContext);
    };
  }, []);

  const run = async (
    work: (request: AcademicRequest) => Promise<void>,
    kind: "group" | "account",
    write: boolean,
  ) => {
    active.current?.abort();
    const controller = new AbortController();
    active.current = controller;
    setIssue(undefined);
    setBusy(true);
    try {
      await work({ state: registration, signal: controller.signal });
    } catch (error) {
      if (!controller.signal.aborted) {
        setIssue(
          kind === "group"
            ? groupIssue(error, write)
            : accountIssue(error, write),
        );
      }
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };

  function resolve(action: IssueAction) {
    if (action === "reauthenticate") {
      window.dispatchEvent(new Event("synthetic-context-switch"));
      return;
    }
    if (screen === 2) {
      void run(
        async (request) => {
          const result = await api.loadGroup(request);
          setRegistration(result.registration);
        },
        "group",
        false,
      );
    } else {
      void run(
        async (request) => {
          const result = operation.current
            ? await api.recoverAccount(request, operation.current)
            : await api.loadAccount(request);
          setRegistration(result.registration);
          setAccount(result.account);
          operation.current = undefined;
        },
        "account",
        false,
      );
    }
  }

  if (screen === 1) {
    return (
      <NameStep
        initialName={registration.display_name ?? ""}
        submitting={busy}
        error={issue?.message}
        onSubmit={(name) => {
          void run(
            async (request) => {
              const result = await identity.save(
                request.state.registration_session_id,
                { display_name: name },
                request.signal,
              );
              const loaded = await api.loadGroup({ ...request, state: result });
              setRegistration(loaded.registration);
              setScreen(2);
            },
            "group",
            true,
          );
        }}
      />
    );
  }
  if (screen === 2) {
    return (
      <AcademicGroupStep
        registration={registration}
        catalog={catalog}
        initialGroup={groupDraft}
        onEdit={setGroupDraft}
        submitting={busy}
        issue={issue}
        onResolve={resolve}
        onBack={() => setScreen(1)}
        onContinueSaved={() => setScreen(3)}
        onSubmit={(input) => {
          void run(
            async (request) => {
              const result = await api.saveGroup(request, input);
              const loaded = await api.loadAccount({
                ...request,
                state: result,
              });
              setRegistration(loaded.registration);
              setAccount(loaded.account);
              setScreen(3);
            },
            "group",
            true,
          );
        }}
      />
    );
  }
  if (screen === 4) {
    return <p role="status">Следующий шаг: подключение бота (тест)</p>;
  }
  function save(input: AccountFormInput) {
    void run(
      async (request) => {
        operation.current = api.beginAccount(request, "save", account);
        const result = await api.saveAccount(request, operation.current, input);
        setRegistration(result.registration);
        setAccount(result.account);
        operation.current = undefined;
      },
      "account",
      true,
    );
  }
  return (
    <UniversityAccountStep
      registration={registration}
      account={account}
      documents={documents}
      submitting={busy}
      issue={issue}
      onResolve={resolve}
      onBack={() => setScreen(2)}
      onContinueSaved={() => setScreen(4)}
      onSubmit={save}
      onRemove={() => {
        void run(
          async (request) => {
            operation.current = api.beginAccount(request, "delete", account);
            const result = await api.removeAccount(request, operation.current);
            setRegistration(result.registration);
            setAccount(result.account);
            operation.current = undefined;
          },
          "account",
          true,
        );
      }}
    />
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Missing test root");
createRoot(root).render(<Fixture />);
