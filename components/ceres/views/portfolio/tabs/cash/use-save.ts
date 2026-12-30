import { useState } from "react";
import { type WriteResult, questionOf, sendWrite } from "../../cash-write";

/**
 * SAVE of a form whose server asks before it keeps a figure that looks like a slip
 * (backend/loan_checks.py): the first press brings the question, the second one saves.
 * The question belongs to what was typed then — change a figure and it is asked anew.
 */
export function useSave(typed: unknown) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [asked, setAsked] = useState<{ of: string; question: string } | null>(null);
  const of = JSON.stringify(typed);
  const question = asked?.of === of ? asked.question : null;

  const send = async (url: string, method: "POST" | "PUT", body: object): Promise<WriteResult> => {
    setBusy(true);
    setError(null);
    const r = await sendWrite(url, method, { ...body, confirmed: question != null });
    setBusy(false);
    const doubt = questionOf(r);
    setAsked(doubt ? { of, question: doubt } : null);
    if (r.status !== "done" && !doubt) setError(r.message);
    return r;
  };
  return {
    busy,
    send,
    /** For <FormShell>. */
    shell: {
      busy,
      error: question ? `${question} Is that right?` : error,
      submitLabel: question ? "Save it as typed" : "Save",
    },
  };
}
