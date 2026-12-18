// The deposit form of DEPOSITS as one state: what is typed, and how far it has
// got on the way to being saved. Pure — the page makes the requests and reports
// back what came of them.
//
//   editing ──PREVIEW──▶ previewing ──answer──▶ previewed ──SAVE──▶ saving ──▶ editing (cleared)
//      ▲                     │                      │                  │
//      └─────── any edit, or a refusal ─────────────┴──── a refusal ───┘
//
// The request is built once, at PREVIEW, and travels with the phase: SAVE sends
// that same object, never the form as it is by then. An answer counts only while
// its own request is the one being waited for, so a preview that arrives after
// an edit is dropped instead of being shown beside different numbers.

import type { AttachedSlip, SlipFill } from "./SlipBox";
import type { Contribution, ContributionIn } from "./api";

export interface DepositFields {
  /** "" = the first member / account of the fund. */
  memberId: string;
  accountId: string;
  date: string;
  amount: string;
  fx: string;
  evidence: string;
  note: string;
  /** The value per unit is typed (`unitPrice`, `reason`), not worked out. */
  manual: boolean;
  unitPrice: string;
  reason: string;
  /** The transfer slip the deposit is made with; its fields as the user left them. */
  slip: AttachedSlip | null;
}

export type DepositPhase =
  | { status: "editing"; error: string }
  | { status: "previewing"; request: ContributionIn }
  | { status: "previewed"; request: ContributionIn; preview: Contribution }
  | { status: "saving"; request: ContributionIn; preview: Contribution };

export interface DepositState {
  fields: DepositFields;
  phase: DepositPhase;
}

export type DepositAction =
  | { type: "edit"; fields: Partial<DepositFields> }
  | { type: "slip"; slip: AttachedSlip | null; filled?: SlipFill }
  | { type: "preview"; request: ContributionIn }
  | { type: "previewOk"; request: ContributionIn; preview: Contribution }
  | { type: "save" }
  | { type: "saveOk"; request: ContributionIn }
  | { type: "refused"; request: ContributionIn; error: string }
  /** The fund changed under the form (a deposit was reversed): preview again. */
  | { type: "fundChanged" };

const EDITING: DepositPhase = { status: "editing", error: "" };

export function emptyDeposit(date: string): DepositState {
  return {
    fields: {
      memberId: "",
      accountId: "",
      date,
      amount: "",
      fx: "",
      evidence: "",
      note: "",
      manual: false,
      unitPrice: "",
      reason: "",
      slip: null,
    },
    phase: EDITING,
  };
}

/** The typed fields, changed. A save already sent is not called back by an edit. */
function edited(state: DepositState, change: Partial<DepositFields>): DepositState {
  return {
    fields: { ...state.fields, ...change },
    phase: state.phase.status === "saving" ? state.phase : EDITING,
  };
}

export function depositReducer(state: DepositState, action: DepositAction): DepositState {
  const { fields, phase } = state;
  switch (action.type) {
    case "edit":
      return edited(state, action.fields);

    case "slip": {
      // A freshly read slip fills the form; the user still checks it.
      const { slip, filled } = action;
      return edited(state, {
        slip,
        ...(filled?.amount ? { amount: filled.amount } : {}),
        ...(filled?.date ? { date: filled.date } : {}),
        ...(filled?.ref ? { evidence: filled.ref } : {}),
      });
    }

    case "preview":
      if (phase.status === "saving") return state;
      return { fields, phase: { status: "previewing", request: action.request } };

    case "previewOk":
      if (phase.status !== "previewing" || phase.request !== action.request) return state;
      return {
        fields,
        phase: { status: "previewed", request: action.request, preview: action.preview },
      };

    case "save":
      return phase.status === "previewed"
        ? { fields, phase: { ...phase, status: "saving" } }
        : state;

    case "saveOk":
      if (phase.status !== "saving" || phase.request !== action.request) return state;
      // Who, where, when and the rate stay for the next deposit.
      return {
        fields: {
          ...fields,
          amount: "",
          evidence: "",
          note: "",
          manual: false,
          unitPrice: "",
          reason: "",
          slip: null,
        },
        phase: EDITING,
      };

    case "refused":
      if (phase.status !== "previewing" && phase.status !== "saving") return state;
      if (phase.request !== action.request) return state;
      return { fields, phase: { status: "editing", error: action.error } };

    case "fundChanged":
      return phase.status === "saving" ? state : { fields, phase: EDITING };

    default: {
      const unhandled: never = action;
      return unhandled;
    }
  }
}

/** The request the form stands for, or null while something it needs is missing. */
export function depositRequest(
  fields: DepositFields,
  memberId: string,
  account: { id: string; currency: string } | undefined
): ContributionIn | null {
  if (!memberId || !account || !fields.date || !(Number(fields.amount) > 0)) return null;
  const { slip } = fields;
  return {
    member_id: memberId,
    account_id: account.id,
    date: fields.date,
    amount: fields.amount,
    currency: account.currency,
    ...(account.currency !== "THB" ? { fx_rate: fields.fx } : {}),
    ...(fields.manual ? { unit_price: fields.unitPrice, price_reason: fields.reason } : {}),
    evidence_ref: fields.evidence,
    note: fields.note,
    ...(slip ? { slip: { sha256: slip.sha256, bank: slip.bank, ...slip.fields } } : {}),
  };
}
