import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { App } from "./app/App";
import { startPlatform } from "./platform";
import "./shared/ui/tokens.css";
import "./shared/ui/base.css";

const root = document.getElementById("root");
if (!root) throw new Error("Missing root element");

const platform = startPlatform();
const reactRoot = createRoot(root);
const dispose = () => {
  window.removeEventListener("pagehide", onPageHide);
  reactRoot.unmount();
  platform.dispose();
};
const onPageHide = (event: PageTransitionEvent) => {
  if (!event.persisted) dispose();
};
window.addEventListener("pagehide", onPageHide);
import.meta.hot?.dispose(dispose);
reactRoot.render(
  <StrictMode>
    <App platform={platform} />
  </StrictMode>,
);
