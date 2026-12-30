"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useSetAtom } from "jotai";
import { useCallback } from "react";
import { toast } from "sonner";

import { cashWrittenAtom } from "../atoms/quick-cash";
import { sendWrite } from "../views/portfolio/cash-write";
import { fmtAmt } from "../views/portfolio/helpers";

const LOANS = "/api/v2/portfolio/loans";

/** PAID on the notice of the day: the whole instalment, paid today, as the button in
 *  PORT → CASH → Loans records it, out of the reserve as far as that goes — and UNDO right after. */
export function usePayInstalment() {
  const qc = useQueryClient();
  const written = useSetAtom(cashWrittenAtom);
  return useCallback(
    async (loanId: string, due: string) => {
      const reread = () => {
        void qc.invalidateQueries({ queryKey: ["portfolio"] });
        written((n) => n + 1);
      };
      const r = await sendWrite(`${LOANS}/${loanId}/paid`, "POST", {
        due,
        on: "TODAY",
        use_reserve: true,
      });
      reread();
      if (r.status !== "done") {
        toast("Not recorded", { description: r.message });
        return;
      }
      const [paid, reserve] = [Number(r.body.amount), Number(r.body.from_reserve)];
      toast(`Recorded · ฿${fmtAmt(paid)}`, {
        ...(reserve > 0 && {
          description:
            reserve < paid ? `฿${fmtAmt(reserve)} of it from the reserve` : "From the reserve",
        }),
        action: {
          label: "UNDO",
          onClick: async () => {
            const u = await sendWrite(`${LOANS}/${loanId}/events/${r.body.id}/reverse`, "POST");
            reread();
            toast(
              u.status === "done" ? "Undone" : "Not undone",
              u.status === "done" ? {} : { description: u.message }
            );
          },
        },
      });
    },
    [qc, written]
  );
}
