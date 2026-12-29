import type { ReactNode } from "react";

/** Horizontally scrollable table container that keyboard users can focus and scroll (WCAG 2.1.1). */
export function TableRegion({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="table-wrap" role="region" aria-label={label} tabIndex={0}>
      {children}
    </div>
  );
}
