import type { ReactElement } from "react";
import all from "../content/titles.json";
import { Layout } from "./components/Layout";
import { Ask } from "./pages/Ask";
import { Document } from "./pages/Document";
import { Documents } from "./pages/Documents";
import { Home } from "./pages/Home";
import { How } from "./pages/How";
import { NotFound } from "./pages/NotFound";
import { Results } from "./pages/Results";

export type Route = { path: string; file: string; title: string; description: string; page: ReactElement };

/** Every page of the site. Each becomes one HTML file. */
export const routes: Route[] = [
  { path: "/", file: "index.html", title: "ClauseIQ: paperwork that doesn’t add up goes to a person",
    description: "ClauseIQ reads Indian loan, claim and identity papers, checks them against fixed rules, and sends the ones that fail to a person. Recorded results, good and bad.", page: <Home /> },
  { path: "/documents", file: "documents/index.html", title: "Documents, ClauseIQ",
    description: "Twelve made-up documents, the fields read from them, and why each was approved or sent to a person.", page: <Documents /> },
  ...all.map((d) => ({ path: `/documents/${d.slug}`, file: `documents/${d.slug}/index.html`, title: `${d.title}, ClauseIQ`,
    description: `A made-up document and the fields ClauseIQ read from it: ${d.title.toLowerCase()}.`, page: <Document {...d} all={all} /> })),
  { path: "/ask", file: "ask/index.html", title: "Ask a question, ClauseIQ",
    description: "Recorded questions with their answers, citations and the text behind them, and a live model to try with your own question.", page: <Ask /> },
  { path: "/results", file: "results/index.html", title: "Results, ClauseIQ",
    description: "Three tests of ClauseIQ, with what held up and what did not.", page: <Results /> },
  { path: "/how-it-works", file: "how-it-works/index.html", title: "How it works, ClauseIQ",
    description: "The steps, what is under the hood, the trade-offs and the known problems.", page: <How /> },
];
export const missing: Route = { path: "/404", file: "404.html", title: "No page here, ClauseIQ", description: "There is no page at this address.", page: <NotFound /> };

export function find(pathname: string): Route {
  const path = pathname.replace(/(\/index\.html|\.html|\/)$/, "") || "/";
  return routes.find((r) => r.path === path) ?? missing;
}
export const App = ({ route }: { route: Route }) => <Layout path={route.path}>{route.page}</Layout>;
