import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type ComponentType, lazy, Suspense, useEffect, useState } from "react";
import { ApiError, api, type Me, post, setCsrf } from "./api/client";
import { type Theme, ThemeContext } from "./components/theme";
import { Brand, Icon } from "./components/icons";
import { ConfirmIdentity } from "./components/ConfirmIdentity";
import { Login } from "./pages/Login";
import { Overview } from "./pages/Overview";
import { Link, navigate, useLocation } from "./router";

type PageOf = ComponentType<{ me: Me }>;
const page = (load: () => Promise<PageOf>) => lazy(async () => ({ default: await load() }));

// `needs` hides a page the server would refuse; the server still checks every request.
const PAGES: { path: string; label: string; icon: string; group: string; Page: PageOf; needs?: string }[] = [
  {
    path: "/",
    label: "Data & quality",
    icon: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3",
    group: "Data",
    Page: Overview,
  },
  {
    path: "/series",
    label: "Series explorer",
    icon: "M3 16l5-6 4 3 8-9M3 21h18",
    group: "Data",
    Page: page(async () => (await import("./pages/Explorer")).Explorer),
  },
  {
    path: "/forecast",
    label: "Forecast studio",
    icon: "M3 18h18M7 18a5 5 0 0 1 10 0M12 5v4M4.5 10l2 2M19.5 10l-2 2",
    group: "Forecast",
    Page: page(async () => (await import("./pages/ForecastStudio")).ForecastStudio),
  },
  {
    path: "/backtests",
    label: "Backtests",
    icon: "M4 12a8 8 0 1 0 2.5-5.8M4 4v4h4M12 8v4l3 2",
    group: "Forecast",
    Page: page(async () => (await import("./pages/Backtests")).Backtests),
  },
  {
    path: "/decide",
    label: "Decision lab",
    icon: "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18M12 8a4 4 0 1 0 0 8a4 4 0 0 0 0-8",
    group: "Decide",
    Page: page(async () => (await import("./pages/DecisionLab")).DecisionLab),
  },
  {
    path: "/experiments",
    label: "Experiments",
    icon: "M9 3h6M10 3v6L4.5 18.5A1.7 1.7 0 0 0 6 21h12a1.7 1.7 0 0 0 1.5-2.5L14 9V3M7.5 15h9",
    group: "Decide",
    Page: page(async () => (await import("./pages/Experiments")).Experiments),
  },
  {
    path: "/drift",
    label: "Drift",
    icon: "M3 9c3-4 6-4 9 0s6 4 9 0M3 16c3-4 6-4 9 0s6 4 9 0",
    group: "Watch",
    Page: page(async () => (await import("./pages/Drift")).Drift),
  },
  {
    path: "/registry",
    label: "Model registry",
    icon: "M12 3l9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5",
    group: "Watch",
    Page: page(async () => (await import("./pages/Registry")).Registry),
  },
  {
    path: "/runs",
    label: "Run history",
    icon: "M4 6h16M4 12h16M4 18h10",
    group: "Workspace",
    Page: page(async () => (await import("./pages/RunHistory")).RunHistory),
  },
  {
    path: "/audit",
    label: "Audit trail",
    icon: "M12 3l8 3v6c0 5-3.4 8-8 9-4.6-1-8-4-8-9V6zM8.5 12l2.5 2.5 4.5-5",
    group: "Workspace",
    Page: page(async () => (await import("./pages/Audit")).Audit),
    needs: "audit",
  },
  {
    path: "/settings",
    label: "Settings",
    icon: "M4 7h9M17 7h3M4 17h3M11 17h9M13 7a2 2 0 1 0 4 0a2 2 0 1 0-4 0M7 17a2 2 0 1 0 4 0a2 2 0 1 0-4 0",
    group: "Workspace",
    Page: page(async () => (await import("./pages/Settings")).Settings),
  },
];

function initialTheme(): Theme {
  const saved = localStorage.getItem("chronos-theme");
  const t: Theme = saved === "dark" ? "dark" : "light"; // light is the product's look; dark is a choice
  document.documentElement.dataset.theme = t;
  return t;
}

function useMe() {
  return useQuery({
    queryKey: ["me"],
    queryFn: async () => {
      const me = await api<Me>("/me");
      setCsrf(me.csrf_token);
      return me;
    },
    retry: false,
    staleTime: 30_000,
  });
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(initialTheme);
  const me = useMe();
  const qc = useQueryClient();
  const { path } = useLocation();
  const signedIn = !!me.data;
  useEffect(() => {
    // on a phone the menu scrolls sideways: keep the current page in view
    // (scrollIntoView would also move the start of keyboard navigation past the skip link)
    const link = document.querySelector(".nav [aria-current]")?.getBoundingClientRect();
    const nav = document.querySelector(".nav");
    if (link && nav)
      nav.scrollLeft += link.left + link.width / 2 - nav.getBoundingClientRect().left - nav.clientWidth / 2;
  }, [path, signedIn]);

  const toggleTheme = () => {
    const next: Theme = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next; // before render, so charts read the new tokens
    localStorage.setItem("chronos-theme", next);
    setTheme(next);
  };

  if (me.isPending)
    return (
      <p className="loading" style={{ padding: 24 }}>
        Checking session…
      </p>
    );
  if (me.error) {
    if (me.error instanceof ApiError && me.error.status === 401) return <Login />;
    return (
      <div className="callout bad" role="alert" style={{ margin: 24 }}>
        <div>
          <strong>Cannot reach the CHRONOS X API.</strong>
          {me.error.message}. Is <code>scripts/start</code> running?
        </div>
      </div>
    );
  }

  const ws = me.data.workspace;
  const pages = PAGES.filter((p) => !p.needs || me.data.permissions.includes(p.needs));
  const current = PAGES.find((p) => p.path === path) ?? PAGES[0];
  const allowed = pages.includes(current);
  const logout = async () => {
    await post("/sessions/logout").catch(() => undefined);
    qc.clear();
    navigate("/");
    await me.refetch();
  };

  return (
    <ThemeContext.Provider value={theme}>
      <a className="skip" href="#main">
        Skip to content
      </a>
      <div className="shell">
        <div className="rail glass">
          <Brand />
          <nav className="nav" aria-label="Workflow">
            <ul>
              {[...new Set(pages.map((p) => p.group))].map((group) => (
                <li key={group}>
                  <span className="nav-group">{group}</span>
                  <ul>
                    {pages
                      .filter((p) => p.group === group)
                      .map((p) => (
                        <li key={p.path}>
                          <Link to={p.path}>
                            <span className="marker" />
                            <Icon d={p.icon} />
                            {p.label}
                          </Link>
                        </li>
                      ))}
                  </ul>
                </li>
              ))}
            </ul>
          </nav>
        </div>
        <header className="context glass" aria-label="Workspace context">
          <dl>
            <div>
              <dt>Workspace</dt>
              <dd>{ws.name}</dd>
            </div>
            <div>
              <dt>Simulated date</dt>
              <dd className="num">{ws.sim_date}</dd>
            </div>
            <div>
              <dt>Visible cutoff (UTC)</dt>
              <dd className="num">{ws.cutoff?.replace("T", " ").slice(0, 16)}</dd>
            </div>
            <div>
              <dt>Signed in</dt>
              <dd>
                {me.data.email} · {me.data.role}
              </dd>
            </div>
          </dl>
          {ws.simulation && <span className="sim-badge">Simulation · synthetic data</span>}
          <div className="actions">
            <button className="btn quiet" onClick={toggleTheme} aria-pressed={theme === "dark"}>
              {theme === "dark" ? "Light theme" : "Dark theme"}
            </button>
            <button className="btn quiet" onClick={logout}>
              Sign out
            </button>
          </div>
        </header>
        <ConfirmIdentity />
        <main id="main" tabIndex={-1}>
          <p className="crumb glass">{current.group}</p>
          {allowed ? (
            <Suspense fallback={<p className="loading">Loading {current.label.toLowerCase()}…</p>}>
              <current.Page me={me.data} />
            </Suspense>
          ) : (
            <div className="empty">
              <strong>{current.label} is not available to your role.</strong>
              <span>
                Role {me.data.role} lacks the “{current.needs}” permission.
              </span>
            </div>
          )}
        </main>
        <footer className="app-foot glass">
          <Brand />
          <span>
            {ws.simulation ? "Every figure here comes from synthetic data." : "Decide tomorrow, tonight."}
          </span>
          <a href="#main">Back to top</a>
        </footer>
      </div>
    </ThemeContext.Provider>
  );
}
