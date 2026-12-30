"use client";

/**
 * TAIL → BACKDROP: the slow setting a stressed day falls into — the cycle, the
 * latest prints, world stock markets, energy, who is crowded, where trading moved. Weekly and monthly
 * figures, and NOT ONE of them is counted in the risk level: that is why they are
 * a tab of their own (2026-12-27) and not further down the page that explains it.
 */

import { errorText } from "../../lib/api";
import { PAGE_COLUMN } from "../portfolio/constants";
import { StableSlot } from "../portfolio/ui/StableSlot";
import { CyclePanel, useCycle } from "./cycle";
import type { Decomposition } from "./decomposition";
import { EnergySection, MacroSection, useMacroContext } from "./macro-context";
import { PositioningPanel } from "./positioning";
import { SectorRotationPanel } from "./sector-rotation";
import { WorldBreadthPanel, useWorldBreadth } from "./world-breadth";

export function BackdropTab({ decomposition }: { decomposition: Decomposition | undefined }) {
  const macro = useMacroContext();
  const cycle = useCycle();
  const breadth = useWorldBreadth();
  const failed = macro.error ? errorText(macro.error) : null;
  return (
    <div className={PAGE_COLUMN}>
      <p className="font-mono text-[10px] text-bb-text-sec">
        The setting, not the alarm: nothing on this page is counted in the risk level.
      </p>
      <StableSlot id="tail-cycle" ready={!cycle.isPending} fallback={230}>
        <CyclePanel />
      </StableSlot>
      <StableSlot
        id="tail-breadth"
        ready={!breadth.isPending && !breadth.data?.pending}
        fallback={190}
      >
        <WorldBreadthPanel />
      </StableSlot>
      <StableSlot id="tail-macro" ready={!macro.isPending} fallback={360}>
        <MacroSection ctx={macro.data} error={failed} realRates={decomposition?.real_rates} />
      </StableSlot>
      <StableSlot id="tail-energy" ready={!macro.isPending} fallback={300}>
        <EnergySection ctx={macro.data} error={failed} spreads={decomposition?.energy} />
      </StableSlot>
      <div className="grid grid-cols-1 items-start gap-x-10 gap-y-9 lg:grid-cols-2">
        <PositioningPanel />
        <SectorRotationPanel />
      </div>
    </div>
  );
}
