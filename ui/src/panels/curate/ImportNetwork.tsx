import { useRef, useState } from "react";
import { ApiError, describeError, post } from "../../api/client";
import { useApp } from "../../state/store";
import { Modal } from "../../components/ui";

interface ImportResult { ok: boolean; imported: Record<string, number>; warnings: string[]; errors?: string[]; dryRun?: boolean }
type Mode = "merge" | "replace";

const MAX_BYTES = 25 * 1024 * 1024;

/** "Import network file…": pick a JSON file, check it on the server (dry run), show what it holds, then import. */
export function ImportButton({ label = "Import file…", className }: { label?: string; className?: string }) {
  const { toast, refreshNetwork, routes } = useApp();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<{ name: string; pkg: unknown } | null>(null);
  const [mode, setMode] = useState<Mode>("merge");
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [problems, setProblems] = useState<string[] | null>(null);
  const [busy, setBusy] = useState(false);

  const check = async (pkg: unknown, m: Mode) => {
    setBusy(true);
    setPreview(null);
    setProblems(null);
    try {
      const r = await post<ImportResult>("/network/import", { package: pkg, mode: m, dryRun: true });
      if (r.ok) setPreview(r);
      else setProblems(r.errors ?? ["The file cannot be imported."]);
    } catch (e) {
      const v = e instanceof ApiError ? (e.body?.violations as { message: string; severity: string }[] | undefined) : undefined;
      setProblems(v?.length ? v.filter((x) => x.severity === "error").map((x) => x.message) : [describeError(e)]);
    } finally {
      setBusy(false);
    }
  };
  const pick = async (f: File) => {
    if (f.size > MAX_BYTES) {
      toast("error", `${f.name} is ${(f.size / 1e6).toFixed(0)} MB; network files are much smaller. Is it the right file?`);
      return;
    }
    let pkg: unknown;
    try {
      pkg = JSON.parse(await f.text());
    } catch (e) {
      toast("error", `${f.name} is not valid JSON: ${(e as Error).message}`);
      return;
    }
    if (!pkg || typeof pkg !== "object" || Array.isArray(pkg)) {
      toast("error", `${f.name} is not a network file (expected an object with stops, routes and buses).`);
      return;
    }
    setFile({ name: f.name, pkg });
    await check(pkg, mode);
  };
  const close = () => {
    setFile(null);
    setPreview(null);
    setProblems(null);
  };
  const run = async () => {
    if (!file) return;
    setBusy(true);
    try {
      const r = await post<ImportResult>("/network/import", { package: file.pkg, mode });
      const c = r.imported;
      toast("ok", `Imported ${c.routes} routes, ${c.stops} stops, ${c.buses} buses from ${file.name}`);
      close();
      await refreshNetwork();
    } catch (e) {
      toast("error", describeError(e));
    } finally {
      setBusy(false);
    }
  };
  const c = preview?.imported;
  return (
    <>
      <button className={className} onClick={() => input.current?.click()} data-testid="import-network">{label}</button>
      <input ref={input} type="file" accept="application/json,.json" hidden data-testid="import-file" onChange={(e) => {
        const f = e.target.files?.[0];
        e.target.value = "";
        if (f) void pick(f);
      }} />
      {file && (
        <Modal title={`Import ${file.name}`} onClose={close}>
          {busy && !preview && !problems && <p className="muted">Checking the file…</p>}
          {problems && (
            <>
              <p>This file cannot be imported. Nothing was changed. Fix these and try again:</p>
              <ul className="violations scroll" data-testid="import-problems">
                {problems.slice(0, 50).map((p, i) => <li key={i} className="error">{p}</li>)}
                {problems.length > 50 && <li className="muted">…and {problems.length - 50} more</li>}
              </ul>
            </>
          )}
          {c && (
            <>
              <p data-testid="import-summary">The file holds <b>{c.routes}</b> routes, <b>{c.stops}</b> stops, <b>{c.segments}</b> congestion
                segments and <b>{c.buses}</b> buses.</p>
              {preview!.warnings.length > 0 && (
                <ul className="violations">{preview!.warnings.map((w, i) => <li key={i} className="warning">{w}</li>)}</ul>
              )}
              <div className="radio-col">
                <label><input type="radio" name="import-mode" checked={mode === "merge"} onChange={() => { setMode("merge"); void check(file.pkg, "merge"); }} />
                  <span><b>Merge</b>: add these and update ones with the same code. Keeps everything else.</span></label>
                <label><input type="radio" name="import-mode" checked={mode === "replace"} onChange={() => { setMode("replace"); void check(file.pkg, "replace"); }} />
                  <span><b>Replace</b>: delete the current network{routes.length ? ` (${routes.length} routes)` : ""} first.</span></label>
              </div>
            </>
          )}
          <div className="btn-row">
            <button onClick={close}>Cancel</button>
            <span className="spacer" />
            <button className="primary" disabled={!c || busy} onClick={run} data-testid="confirm-import">
              {mode === "replace" ? "Replace and import" : "Import"}
            </button>
          </div>
        </Modal>
      )}
    </>
  );
}
