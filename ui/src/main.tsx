import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { connectLive, syncAll } from "./state/socket";
import { useApp } from "./state/store";
import "./styles.css";

async function boot(attempt = 0) {
  try {
    await syncAll();
  } catch (e) {
    // Keep trying: the page may have been opened before the server finished starting.
    if (attempt === 0) useApp.getState().toast("error", `Could not reach the simulator API: ${(e as Error).message} Retrying...`);
    window.setTimeout(() => boot(attempt + 1), Math.min(1000 * (attempt + 1), 5000));
    return;
  }
  if (attempt > 0) useApp.getState().toast("ok", "Connected to the simulator");
  connectLive();
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
void boot();
