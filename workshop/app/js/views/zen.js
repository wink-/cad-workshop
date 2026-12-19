// Zen Visual Designer facade: 4-stage calm workflow
// (1. Design -> 2. Form · Fit · Function -> 3. Instructions -> 4. Build).

import { renderDesignStage } from "./zen-design.js";
import { renderFffStage } from "./zen-fff.js";
import { renderBuildStage, renderInstructionsStage } from "./zen-instructions.js";

export function setZenStage(stage, ctx) {
  return ctx?.setZenStage?.(stage);
}

export async function renderZen(pOrCtx, ticketArg, ctxArg) {
  let p = pOrCtx;
  let ticket = ticketArg;
  let ctx = ctxArg;
  if (!ctx && pOrCtx && typeof pOrCtx === "object" && "screen" in pOrCtx) {
    ctx = pOrCtx;
    p = ctx.getCurrent?.() || null;
    ticket = ctx.getGeneration?.() ?? 0;
  }

  const stage = ctx?.getZenStage?.() || "design";
  if (stage === "fff") return renderFffStage(p, ticket, ctx);
  if (stage === "instructions") return renderInstructionsStage(p, ticket, ctx);
  if (stage === "build") return renderBuildStage(p, ticket, ctx);
  return renderDesignStage(p, ticket, ctx);
}
