import { renderToString } from "react-dom/server";
import { App, missing, type Route, routes } from "./routes";

export const pages = [...routes, missing].map(({ path, file, title, description }: Route) => ({ path, file, title, description }));
export const render = (path: string): string =>
  renderToString(<App route={routes.find((r) => r.path === path) ?? missing} />);
