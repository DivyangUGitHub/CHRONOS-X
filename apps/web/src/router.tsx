import { type MouseEvent, type ReactNode, useSyncExternalStore } from "react";
import { flushSync } from "react-dom";

// Minimal history router: the path picks the page; filters live in the query string so a URL
// can be shared. Only non-secret identifiers are ever placed in the URL.
const listeners = new Set<() => void>();
const notify = () => listeners.forEach((l) => l());
window.addEventListener("popstate", notify);

const subscribe = (l: () => void) => (listeners.add(l), () => listeners.delete(l));
const snapshot = () => location.pathname + location.search;

export function useLocation() {
  useSyncExternalStore(subscribe, snapshot);
  return { path: location.pathname, params: new URLSearchParams(location.search) };
}

export function navigate(to: string, replace = false) {
  const from = location.pathname;
  history[replace ? "replaceState" : "pushState"](null, "", to);
  if (location.pathname === from) return notify();
  const show = () => {
    flushSync(notify);
    window.scrollTo(0, 0);
  };
  if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return show();
  // A second click cancels the first transition; the page still changes, so the rejection is harmless.
  document.startViewTransition(show).ready.catch(() => undefined);
}

/** Read and write one query-string parameter, keeping the others. */
export function useParam(name: string): [string | null, (v: string | null) => void] {
  const { path, params } = useLocation();
  const set = (v: string | null) => {
    const p = new URLSearchParams(location.search);
    if (v == null || v === "") p.delete(name);
    else p.set(name, v);
    const qs = p.toString();
    navigate(path + (qs ? `?${qs}` : ""), true);
  };
  return [params.get(name), set];
}

export function Link({ to, children, ...rest }: { to: string; children: ReactNode; className?: string }) {
  const { path } = useLocation();
  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    navigate(to);
  };
  return (
    <a href={to} onClick={onClick} aria-current={path === to.split("?")[0] ? "page" : undefined} {...rest}>
      {children}
    </a>
  );
}
