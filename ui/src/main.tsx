import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { get } from "./api/client";
import type { Meta, PublisherStatus, SimState } from "./api/types";
import App from "./App";
import { connectLive } from "./state/socket";
import { useApp } from "./state/store";
import "./styles.css";

async function boot() {
  const st = useApp.getState();
  const [meta, sim, publisher] = await Promise.all([
    get<Meta>("/meta"), get<SimState>("/sim/state"), get<PublisherStatus>("/ingest/status"),
  ]);
  st.set({ meta, sim, publisher });
  await st.refreshNetwork();
  connectLive();
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
boot().catch((e) => useApp.getState().toast("error", `Could not reach the simulator API: ${e.message}`));
