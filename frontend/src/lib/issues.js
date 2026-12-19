// Shared helpers for POST /analyze issue objects.
export function severityOf(issue) {
  return ["high", "medium", "low"].includes(issue?.severity)
    ? issue.severity
    : "medium";
}
