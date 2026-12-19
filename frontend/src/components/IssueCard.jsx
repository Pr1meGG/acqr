// Detail view for one issue from POST /analyze.
// Response shape (backend/services/analyzer.py):
//   { line, error, short_explanation, explanation, suggestion, root_cause,
//     severity: "high" | "medium" | "low", type,
//     fix: { type: "patch", changes: [{ line_start, line_end, replacement }] } | null,
//     mental_model?, why_it_happened?, how_to_avoid? }  // optional, may be absent

import { severityOf } from "../lib/issues";

export function SeverityPill({ severity }) {
  return <span className={`pill pill-${severity}`}>{severity}</span>;
}

function sameText(a, b) {
  return a && b && a.trim().toLowerCase() === b.trim().toLowerCase();
}

export default function IssueCard({
  issue,
  codeLines,
  applied,
  stale,
  onApplyFix,
  onJumpToLine,
}) {
  if (!issue) return null;

  const severity = severityOf(issue);
  const title = issue.error || issue.message || "Something to look at";
  const body = issue.explanation || issue.short_explanation || "";
  const why = issue.why_it_happened || issue.root_cause || "";
  const how = issue.how_to_avoid || issue.suggestion || "";
  const changes = issue.fix?.changes?.filter(
    (c) => typeof c?.replacement === "string" && c.line_start >= 1,
  );
  const hasFix = changes?.length > 0;
  const line = issue.line >= 1 ? issue.line : null;

  return (
    <article className="issue-detail">
      <div className="issue-meta">
        <SeverityPill severity={severity} />
        {issue.type && <span className="issue-type">{issue.type}</span>}
        {line && (
          <button
            type="button"
            className="line-chip"
            onClick={() => onJumpToLine(line)}
            title="Show this line in the editor"
          >
            Line {line}
          </button>
        )}
      </div>

      <h2 className="issue-title">{title}</h2>
      {body && <p className="issue-body">{body}</p>}

      {why && !sameText(why, body) && (
        <section className="section">
          <h3>Why it happens</h3>
          <p>{why}</p>
        </section>
      )}

      {how && !sameText(how, why) && (
        <section className="section">
          <h3>What to try</h3>
          <p>{how}</p>
          {issue.mental_model?.analogy_body && (
            <div className="model">
              <p>{issue.mental_model.analogy_body}</p>
              {issue.mental_model.visual_ascii && (
                <pre className="diagram">{issue.mental_model.visual_ascii}</pre>
              )}
            </div>
          )}
        </section>
      )}

      {hasFix && (
        <div className="fix-block">
          <div className="fix-head">
            Suggested fix
            {changes.length === 1 && (
              <span>
                · line {changes[0].line_start}
                {changes[0].line_end > changes[0].line_start
                  ? `–${changes[0].line_end}`
                  : ""}
              </span>
            )}
          </div>
          <pre className="fix-diff" aria-label="Suggested change">
            {changes.flatMap((change, ci) => {
              const removed = codeLines.slice(
                change.line_start - 1,
                change.line_end,
              );
              const added = change.replacement.split("\n");
              return [
                ...removed.map((text, i) => (
                  <span className="dl dl-del" key={`d${ci}-${i}`}>
                    <span className="dl-sign" aria-hidden="true">−</span>
                    {text || " "}
                  </span>
                )),
                ...added.map((text, i) => (
                  <span className="dl dl-add" key={`a${ci}-${i}`}>
                    <span className="dl-sign" aria-hidden="true">+</span>
                    {text || " "}
                  </span>
                )),
              ];
            })}
          </pre>
          <div className="fix-actions">
            {applied ? (
              <>
                <span className="fix-applied">
                  <svg width="14" height="14" viewBox="0 0 14 14" fill="none" aria-hidden="true">
                    <path d="M2.5 7.5 5.5 10.5 11.5 3.5" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  Fix applied
                </span>
                <span className="fix-note">Review again to check it.</span>
              </>
            ) : stale ? (
              <span className="fix-note">
                Code changed since this review — review again before applying.
              </span>
            ) : (
              <>
                <button type="button" className="btn btn-apply" onClick={onApplyFix}>
                  Apply fix
                </button>
                <span className="fix-note">You can undo it in the editor.</span>
              </>
            )}
          </div>
        </div>
      )}
    </article>
  );
}
