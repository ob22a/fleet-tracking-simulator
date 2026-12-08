import { useEffect, useState } from "react";
import { get } from "../../api/client";
import type { AuditEntry } from "../../api/types";
import { useApp } from "../../state/store";
import { Chip, Empty, Section, timeAgo } from "../../components/ui";

interface Contributor { author: string; changes: number; lastChangeAt: string | null }

const ACTION_COLORS: Record<string, string> = { create: "#16a34a", update: "#2563eb", delete: "#dc2626", import: "#7c3aed" };

export default function HistoryPanel() {
  const audit = useApp((s) => s.audit);
  const [people, setPeople] = useState<Contributor[]>([]);
  const [who, setWho] = useState<string | null>(null);
  const [rows, setRows] = useState<AuditEntry[]>(audit);
  useEffect(() => {
    get<Contributor[]>("/network/contributors").then(setPeople).catch(() => undefined);
  }, [audit]);
  useEffect(() => {
    if (!who) setRows(audit);
    else get<AuditEntry[]>(`/network/audit?limit=200&author=${encodeURIComponent(who)}`).then(setRows).catch(() => undefined);
  }, [who, audit]);
  return (
    <>
      <Section title="Contributors">
        <p className="hint">Every change records who made it. Set your name in the top bar so others can see your edits.</p>
        <div className="people">
          {people.map((p) => (
            <button key={p.author} className={`person ${who === p.author ? "on" : ""}`} onClick={() => setWho(who === p.author ? null : p.author)}>
              <span className="avatar">{p.author.slice(0, 2).toUpperCase()}</span>
              <span><b>{p.author}</b><small>{p.changes} changes · {timeAgo(p.lastChangeAt)}</small></span>
            </button>
          ))}
        </div>
      </Section>
      <Section title={who ? `Changes by ${who}` : "Recent changes"}>
        {rows.length === 0 && <Empty>No changes yet.</Empty>}
        <ul className="timeline">
          {rows.map((a) => (
            <li key={a.revision}>
              <Chip color={ACTION_COLORS[a.action] ?? "#64748b"}>{a.action}</Chip>
              <div className="grow">
                <div className="row-title">{a.summary || `${a.action} ${a.entity} ${a.entityCode ?? ""}`}</div>
                <div className="row-sub">rev {a.revision} · {a.author} · {timeAgo(a.at)}</div>
              </div>
            </li>
          ))}
        </ul>
      </Section>
    </>
  );
}
