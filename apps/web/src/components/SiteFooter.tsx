import type { ReactNode } from "react";

/** Drawn like die-cut stickers: a white edge around each shape. Decoration only. */
function Sticker({ name, children }: { name: string; children: ReactNode }) {
  return (
    <svg className={`sticker ${name}`} viewBox="0 0 100 100" aria-hidden="true">
      {children}
    </svg>
  );
}

// a scalloped sun: 12 round petals on a circle
const PETALS = Array.from({ length: 12 }, (_, i) => {
  const a = (i / 12) * Math.PI * 2;
  return [50 + Math.cos(a) * 30, 50 + Math.sin(a) * 30];
});

export function SiteFooter() {
  return (
    <footer className="site-foot">
      <div className="site-foot-cols">
        <div>
          <span className="pill">the question</span>
          <p>
            how many portions
            <br />
            for tomorrow?
          </p>
        </div>
        <div>
          <span className="pill">every evening</span>
          <p>
            reports close at 20:00
            <br />
            the range opens
          </p>
          <a href="#how">See how it works</a>
        </div>
        <div>
          <span className="pill">your workspace</span>
          <p>
            sign in
            <br />
            and decide tonight*
          </p>
          <a href="#sign-in">Go to sign-in</a>
          <small>*The bundled demo uses synthetic data only. No real kitchen was over-ordered.</small>
        </div>
      </div>
      <div className="site-foot-mark">
        <p aria-hidden="true">chronos x</p>
        <Sticker name="sun">
          <g stroke="#fff" strokeWidth={14}>
            {PETALS.map(([x, y]) => (
              <circle key={`${x}${y}`} cx={x} cy={y} r={10} />
            ))}
          </g>
          <g fill="#ffc24b">
            {PETALS.map(([x, y]) => (
              <circle key={`${x}${y}`} cx={x} cy={y} r={10.5} />
            ))}
            <circle cx={50} cy={50} r={31} />
          </g>
          <circle cx={50} cy={50} r={19} fill="#ff7a2f" />
          <path
            d="M42 47v1M58 47v1M42 54q8 8 16 0"
            stroke="#171a33"
            strokeWidth={3.5}
            strokeLinecap="round"
            fill="none"
          />
        </Sticker>
        <Sticker name="clock">
          <circle cx={50} cy={50} r={44} fill="#171a33" stroke="#fff" strokeWidth={6} />
          <circle cx={50} cy={50} r={33} fill="#c9d6ff" />
          {/* eight o'clock */}
          <path
            d="M50 28V50L33 60"
            stroke="#171a33"
            strokeWidth={6}
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
          />
        </Sticker>
        <Sticker name="range">
          <rect x={5} y={14} width={90} height={72} rx={18} fill="#ffd9ec" stroke="#fff" strokeWidth={6} />
          <path d="M44 52L84 28V74Z" fill="#ff7a2f" opacity={0.55} />
          <path
            d="M17 58l9-14 9 12 9-4"
            stroke="#2f4bd6"
            strokeWidth={5}
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
          />
          <path
            d="M44 52L83 48"
            stroke="#b8480c"
            strokeWidth={5}
            strokeLinecap="round"
            strokeDasharray="6 8"
          />
        </Sticker>
        <Sticker name="done">
          <path
            d="M50 5l11 9 14-2 5 13 13 6-2 14 8 12-10 9-1 14-14 3-8 12-13-5-13 5-8-12-14-3-1-14L7 57l8-12-2-14 13-6 5-13 14 2Z"
            fill="#0f9d7a"
            stroke="#fff"
            strokeWidth={6}
            strokeLinejoin="round"
          />
          <path
            d="M33 51l12 12 23-25"
            stroke="#fff"
            strokeWidth={8}
            strokeLinecap="round"
            strokeLinejoin="round"
            fill="none"
          />
        </Sticker>
      </div>
    </footer>
  );
}
