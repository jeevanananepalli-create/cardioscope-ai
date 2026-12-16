"use client";

import { Fragment, type ReactNode, useState } from "react";

import { Notice } from "@/components/common/Notice";
import type { Briefing, RecalledMemory } from "@/types/followup";

export type BriefingState =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "error"; message: string }
  | { status: "ready"; briefing: Briefing };

const CITATION = /\[([MC]\d+)\]/g;

/** Briefing text: lines ending in ":" are headings, "- " lines are bullets, [M1]/[C1] are memory citations. */
function BriefingText({ text, onCite, active }: { text: string; onCite: (ref: string) => void; active: string | null }) {
  const withCitations = (line: string): ReactNode[] =>
    line.split(CITATION).map((part, i) =>
      i % 2 === 1 ? (
        <button key={i} type="button" className="cite" data-active={active === part || undefined}
          onClick={() => onCite(part)} aria-label={`Show memory ${part}`}>
          {part}
        </button>
      ) : (
        <Fragment key={i}>{part}</Fragment>
      ),
    );
  const blocks: ReactNode[] = [];
  let bullets: ReactNode[] = [];
  const flush = () => {
    if (bullets.length) blocks.push(<ul key={`ul${blocks.length}`}>{bullets}</ul>);
    bullets = [];
  };
  text.split("\n").forEach((raw, i) => {
    const line = raw.trim().replace(/^\*\*(.*)\*\*$/, "$1");
    if (!line) return;
    if (/^[-*•]\s+/.test(line)) {
      bullets.push(<li key={i}>{withCitations(line.replace(/^[-*•]\s+/, ""))}</li>);
      return;
    }
    flush();
    if (/^[^.]{2,60}:$/.test(line)) blocks.push(<h4 key={i}>{line.slice(0, -1)}</h4>);
    else blocks.push(<p key={i}>{withCitations(line)}</p>);
  });
  flush();
  return <div className="briefing__text">{blocks}</div>;
}

function MemoryList({ memories, active }: { memories: RecalledMemory[]; active: string | null }) {
  if (memories.length === 0) return null;
  return (
    <details className="memories" open={active !== null || undefined}>
      <summary>
        {memories.length} memories recalled ({memories.filter((m) => m.scope === "patient").length} about this patient,{" "}
        {memories.filter((m) => m.scope === "clinic").length} from other patients’ outcomes)
      </summary>
      <ol>
        {memories.map((m) => (
          <li key={m.ref} id={`memory-${m.ref}`} data-active={active === m.ref || undefined}>
            <span className={`memories__ref memories__ref--${m.scope}`}>{m.ref}</span>
            <div>
              <div className="memories__meta">
                {m.occurred ? m.occurred.slice(0, 10) : "undated"}
                {m.type ? ` · ${m.type}` : ""}
                {m.tags.filter((t) => t.startsWith("event:")).map((t) => ` · ${t.slice(6)}`)}
              </div>
              {m.text}
            </div>
          </li>
        ))}
      </ol>
    </details>
  );
}

interface BriefingCardProps {
  title: string;
  subtitle: string;
  state: BriefingState;
  tone: "plain" | "memory";
}

export function BriefingCard({ title, subtitle, state, tone }: BriefingCardProps) {
  const [active, setActive] = useState<string | null>(null);
  return (
    <article className={`briefing briefing--${tone}`} aria-busy={state.status === "loading"}>
      <header className="briefing__header">
        <h3>{title}</h3>
        <p>{subtitle}</p>
      </header>
      {state.status === "idle" ? <p className="small muted">Not generated yet.</p> : null}
      {state.status === "loading" ? <div className="skeleton" style={{ height: 160 }} aria-label="Writing the briefing" /> : null}
      {state.status === "error" ? <Notice tone="error" title="The briefing could not be written.">{state.message}</Notice> : null}
      {state.status === "ready" ? (
        <>
          {state.briefing.memory_error ? (
            <Notice tone="warning" title="Memory could not be recalled.">{state.briefing.memory_error}</Notice>
          ) : null}
          <BriefingText text={state.briefing.text} active={active}
            onCite={(ref) => {
              setActive(ref);
              requestAnimationFrame(() => document.getElementById(`memory-${ref}`)?.scrollIntoView?.({ block: "nearest" }));
            }} />
          <MemoryList memories={state.briefing.memories} active={active} />
          <p className="briefing__foot">
            {state.briefing.llm.used ? `Written by ${state.briefing.llm.model}` : "Template briefing (no LLM used)"}
            {state.briefing.mode === "memory"
              ? ` · memory: ${state.briefing.memory_backend === "hindsight" ? "Hindsight" : "local fallback"}`
              : " · no memory"}
          </p>
        </>
      ) : null}
    </article>
  );
}
