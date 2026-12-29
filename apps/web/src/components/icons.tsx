const PATHS = {
  wait: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18M12 7v5l3 2",
  run: "M7 4l12 8-12 8z",
  pause: "M8 5v14M16 5v14",
  stop: "M6 6h12v12H6z",
  ok: "M4 12.5l5.5 5.5L20 6.5",
  bad: "M5 5l14 14M19 5L5 19",
  warn: "M12 4v10M12 19v.5",
  info: "M12 10v10M12 4.5v.5",
};

/** Status marks, drawn so they look the same on every system. The text beside them carries the meaning. */
export function Mark({ name, size = 11 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={3.5}
      strokeLinecap="square"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  );
}

/** Line icons for navigation; the label beside each one carries the meaning. */
export function Icon({ d }: { d: string }) {
  return (
    <svg
      width={20}
      height={20}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.9}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={d} />
    </svg>
  );
}

export function Brand() {
  return (
    <div className="brand">
      CHRONOS <b>X</b>
    </div>
  );
}
