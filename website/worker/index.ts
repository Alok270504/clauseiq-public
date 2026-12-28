import { answer } from "./api";
import type { Env } from "./live";

export { Ledger } from "./ledger";

/** The whole backend: everything under /api/, and finished files for everything else. */
export default {
  fetch(request: Request, env: Env): Promise<Response> {
    return new URL(request.url).pathname.startsWith("/api/") ? answer(request, env) : env.ASSETS.fetch(request);
  },
};
