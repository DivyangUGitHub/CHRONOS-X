import { useQuery, useQueryClient } from "@tanstack/react-query";
import { lazy, type PointerEvent, type ReactNode, type SubmitEvent, Suspense, useState } from "react";
import { ApiError, api, post, setCsrf } from "../api/client";
import { Brand, Mark } from "../components/icons";
import { SiteFooter } from "../components/SiteFooter";
import { MODEL_NAMES } from "../lib/models";

// WebGL is loaded only on this page. It is decoration, so a failed download must not take the sign-in form with it.
const Orrery = lazy(() => import("../components/Orrery").catch(() => ({ default: () => <></> })));

/** Explains the product in one picture. The shapes are drawn by hand and carry no data. */
function EveningDiagram() {
  return (
    <figure className="evening panel">
      <svg
        viewBox="0 0 640 250"
        role="img"
        aria-label="Diagram: reports up to 20:00, then a widening range of possible demand, with the chosen quantity above the middle of the range"
      >
        <path
          className="past"
          pathLength={1}
          d="M0 150 L40 118 L80 132 L120 92 L160 104 L200 168 L240 176 L280 140 L320 112 L360 122"
          fill="none"
          stroke="var(--observed)"
          strokeWidth={4}
          strokeLinejoin="round"
        />
        <path d="M360 24V222" stroke="var(--ink-3)" strokeDasharray="3 5" />
        <text x={360} y={244} textAnchor="middle">
          20:00, reports close
        </text>
        <g className="future">
          <path
            d="M360 122 L450 62 L540 40 L640 22 V206 L540 188 L450 168Z"
            fill="var(--sun)"
            opacity={0.3}
          />
          <path
            d="M360 122 L450 84 L540 68 L640 54 V170 L540 156 L450 142Z"
            fill="var(--sun)"
            opacity={0.45}
          />
          <path
            d="M360 122 L450 112 L540 110 L640 108"
            fill="none"
            stroke="var(--sun)"
            strokeWidth={4}
            strokeDasharray="8 6"
          />
        </g>
        <g className="chosen">
          <circle
            cx={450}
            cy={96}
            r={10}
            fill="var(--decision)"
            stroke="var(--paper-raised)"
            strokeWidth={3}
          />
          <text className="choice" x={330} y={18}>
            Prepare this many
          </text>
        </g>
      </svg>
      <figcaption>
        Illustration. When a missing portion costs more than a wasted one, the choice sits above the middle.
      </figcaption>
    </figure>
  );
}

const ENGINES: { name: string; claim: string; detail: string; art: ReactNode }[] = [
  {
    name: "Chronos",
    claim: "A range, not a single number.",
    detail:
      "Every forecast shows its median and its uncertainty, and is compared with simple baselines on past days it never saw.",
    art: (
      <>
        <path d="M100 60L230 14V106Z" fill="var(--sun)" opacity={0.3} />
        <path d="M100 60L230 36V84Z" fill="var(--sun)" opacity={0.5} />
        <path d="M10 74l22-30 24 26 22-18 22 8" stroke="var(--observed)" />
        <path d="M100 60h130" stroke="var(--forecast)" strokeDasharray="2 12" />
      </>
    ),
  },
  {
    name: "Janus",
    claim: "Knows when a model has gone stale.",
    detail:
      "Watches inputs and errors for drift. A new model has to win a shadow comparison and a reviewer's approval before it takes over.",
    art: (
      <>
        <path d="M10 60c30-34 44 34 74 0s44-10 66-14 50-20 80-34" stroke="var(--forecast)" />
        <path d="M10 60c30-34 44 34 74 0s44 34 74 0 42-10 72 0" stroke="var(--observed)" />
        <circle cx={118} cy={55} r={11} fill="var(--paper-raised)" stroke="var(--ink)" />
      </>
    ),
  },
  {
    name: "Oracle",
    claim: "Turns the range into a quantity.",
    detail:
      "Weighs the cost of running out against the cost of waste, then tests the rule in a simulated experiment.",
    art: (
      <>
        <path d="M16 12C40 130 130 112 226 34" stroke="var(--observed)" />
        <path d="M94 92v22" stroke="var(--ink-3)" strokeDasharray="1 9" />
        <circle cx={94} cy={90} r={11} fill="var(--sun)" stroke="var(--paper-raised)" />
      </>
    ),
  },
];

/** The light on each card follows the pointer. */
const glow = (e: PointerEvent<HTMLUListElement>) => {
  const card = (e.target as Element).closest("li");
  if (!card) return;
  const box = card.getBoundingClientRect();
  card.style.setProperty("--x", `${e.clientX - box.left}px`);
  card.style.setProperty("--y", `${e.clientY - box.top}px`);
};

/** Two identical halves, so the loop has no seam. Repeats what the page says elsewhere, hence hidden from readers. */
function Marquee({ className, children }: { className: string; children: ReactNode }) {
  return (
    <div className={`marquee ${className}`} aria-hidden="true">
      <div>
        <p>{children}</p>
        <p>{children}</p>
      </div>
    </div>
  );
}

export function Login() {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [paused, setPaused] = useState(false);
  const options = useQuery({
    queryKey: ["sign-in-options"],
    queryFn: () => api<{ local: boolean; organization: boolean }>("/sessions/options"),
  }).data;

  const submit = async (e: SubmitEvent<HTMLFormElement>) => {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const r = await post<{ csrf_token: string }>("/sessions", {
        email: f.get("email"),
        password: f.get("password"),
      });
      setCsrf(r.csrf_token);
      await qc.invalidateQueries({ queryKey: ["me"] });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Sign-in failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className={paused ? "landing paused" : "landing"}>
      <header className="glass">
        <Brand />
        <nav aria-label="Page">
          <a href="#how">How it works</a>
          <a href="#engines">Engines</a>
          <a href="#models">Models</a>
        </nav>
        <button
          type="button"
          className="btn quiet motion-toggle"
          aria-label={paused ? "Resume motion" : "Pause motion"}
          onClick={() => setPaused(!paused)}
        >
          <Mark name={paused ? "run" : "pause"} size={16} />
        </button>
        <a className="btn primary" href="#sign-in">
          Open workspace
        </a>
      </header>
      <section className="masthead">
        <Suspense fallback={null}>
          <Orrery paused={paused} />
        </Suspense>
        <div className="masthead-copy">
          <h1>
            <span>Decide</span> <span className="is-forecast">tomorrow</span>{" "}
            <span className="is-decision">tonight.</span>
          </h1>
          <p>
            How many portions should we prepare tomorrow, what could go wrong, and has the model stopped
            working? One workspace answers all three.
          </p>
        </div>
        <form id="sign-in" className="login-form glass" onSubmit={submit} aria-describedby="login-note">
          <h2>Sign in to your workspace</h2>
          <label className="field">
            <span>Email</span>
            <input
              name="email"
              type="email"
              autoComplete="username"
              required
              defaultValue="analyst@northwind.demo"
            />
          </label>
          <label className="field">
            <span>Password</span>
            <input name="password" type="password" autoComplete="current-password" required />
          </label>
          {error && (
            <p className="callout bad" role="alert">
              {error}
            </p>
          )}
          <button className="btn primary" disabled={busy}>
            {busy ? "Signing in…" : "Sign in"}
          </button>
          {options?.organization && (
            <a className="btn" href="/api/v1/sessions/oidc/start">
              Continue with your organization
            </a>
          )}
          <p id="login-note" className="muted" style={{ fontSize: "var(--text-xs)" }}>
            Local demo: accounts are generated by <code>scripts/seed</code> and stored in{" "}
            <code>data/demo_credentials.json</code> on this machine. All data is synthetic.
          </p>
        </form>
      </section>
      <Marquee className="verbs">
        {["Observe", "forecast", "Decide", "commit", "Watch", "learn"].map((w) => (
          <span key={w}>{w}</span>
        ))}
      </Marquee>
      <section className="evening-section" id="how" aria-labelledby="how-h">
        <div>
          <h2 id="how-h">The reports close. The range opens. You choose.</h2>
          <p>
            A forecast only reads what was known at the cutoff. Later corrections are kept as new revisions,
            so past results stay honest.
          </p>
        </div>
        <EveningDiagram />
      </section>
      <section id="engines" aria-labelledby="engines-h">
        <h2 id="engines-h">Three engines, one evening.</h2>
        <ul className="engines" onPointerMove={glow}>
          {ENGINES.map(({ name, claim, detail, art }) => (
            <li key={name} className="panel">
              <svg viewBox="0 0 240 120" aria-hidden="true">
                {art}
              </svg>
              <h3>{name}</h3>
              <strong>{claim}</strong>
              <p>{detail}</p>
            </li>
          ))}
        </ul>
      </section>
      <section className="models" id="models" aria-labelledby="models-h">
        <h2 id="models-h">{MODEL_NAMES.length} forecasters compete. The simple ones often win.</h2>
        <p>
          From a weekly naive rule to transformers, all of them are scored on the same past evenings. None is
          assumed to be better because it is bigger.
        </p>
        <ul className="visually-hidden">
          {MODEL_NAMES.map((m) => (
            <li key={m}>{m}</li>
          ))}
        </ul>
        <Marquee className="names">
          {MODEL_NAMES.map((m) => (
            <span key={m}>{m}</span>
          ))}
        </Marquee>
      </section>
      <SiteFooter />
    </main>
  );
}
