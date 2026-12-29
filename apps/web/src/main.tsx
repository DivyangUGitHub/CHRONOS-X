import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "@fontsource/open-sauce-one/latin-400.css";
import "@fontsource/open-sauce-one/latin-600.css";
import "@fontsource/open-sauce-one/latin-700.css";
import "@fontsource/peace-sans/latin-400.css";
import "./styles/tokens.css";
import "./styles/layout.css";
import "./styles/landing.css";

const queryClient = new QueryClient({
  defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } },
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App />
    </QueryClientProvider>
  </StrictMode>,
);
