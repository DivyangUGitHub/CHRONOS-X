import type { ComponentProps } from "react";
import type { RunState } from "../api/client";
import { Mark } from "./icons";

const STYLE: Record<RunState, [string, ComponentProps<typeof Mark>["name"]]> = {
  QUEUED: ["info", "wait"],
  RUNNING: ["info live", "run"],
  INTERRUPTED: ["warn", "warn"],
  SUCCEEDED: ["good", "ok"],
  FAILED: ["bad", "bad"],
  CANCELLED: ["warn", "stop"],
};

export function RunBadge({ state }: { state: RunState }) {
  const [cls, icon] = STYLE[state];
  return (
    <span className={`tag ${cls}`}>
      <Mark name={icon} /> {state.toLowerCase()}
    </span>
  );
}
