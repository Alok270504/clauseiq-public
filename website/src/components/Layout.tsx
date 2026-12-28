import type { ReactNode } from "react";

export const DISCLOSURE =
  "Recorded results from a real local run, except where marked Live. The sample documents are made up.";

export const CREDIT = "Built by Alok Mohanty with AI coding tools.";

const NAV = [
  ["/documents", "Documents"],
  ["/ask", "Ask"],
  ["/results", "Results"],
  ["/how-it-works", "How it works"],
] as const;

function switchTheme() {
  const root = document.documentElement;
  const next = root.dataset.theme === "dark" ? "light" : "dark";
  root.dataset.theme = next;
  try {
    localStorage.setItem("theme", next);
  } catch {
    // Storage can be blocked. The choice then lasts for this page only.
  }
}

export function Layout({ path, children }: { path: string; children: ReactNode }) {
  return (
    <>
      <a href="#main" className="absolute left-4 -top-20 z-20 bg-ink px-4 py-2 text-paper focus:top-3">
        Skip to the content
      </a>
      <header className="wrap">
        <div className="flex flex-wrap items-center gap-x-7 gap-y-1 pt-3 pb-1.5 md:pt-4 md:pb-3">
          <a href="/" className="flex min-h-11 items-center pt-1 font-display text-[1.6rem] leading-none font-medium" aria-current={path === "/" ? "page" : undefined}>
            ClauseIQ
          </a>
          <nav aria-label="Main" className="order-3 -mx-1.5 flex w-[calc(100%+0.75rem)] justify-between md:order-none md:mx-0 md:ml-auto md:w-auto md:gap-3">
            {NAV.map(([href, name]) => (
              <a key={href} href={href} aria-current={path.startsWith(href) ? "page" : undefined}
                className="flex min-h-11 items-center px-1.5 underline-offset-[0.35em] hover:underline aria-[current]:font-semibold aria-[current]:underline aria-[current]:decoration-2 md:px-2">
                {name}
              </a>
            ))}
          </nav>
          <button type="button" className="btn ml-auto md:ml-0" onClick={switchTheme}>
            <span className="dark:hidden">Dark<span className="sr-only"> colours</span></span>
            <span className="hidden dark:inline">Light<span className="sr-only"> colours</span></span>
          </button>
        </div>
        <p className="border-y border-rule py-2 text-[0.95rem] leading-snug text-soft">{DISCLOSURE}</p>
      </header>
      <main id="main" className="wrap" tabIndex={-1}>{children}</main>
      <footer className="wrap mt-20 pb-10">
        <div className="border-t border-rule pt-4 text-[0.95rem] text-soft">
          <p>{DISCLOSURE}</p>
          <p className="mt-1">
            No tracking and no cookies. Names, numbers and people in the samples are invented.{" "}
            <a className="link" href="/licences.txt">Font and code licences</a>
          </p>
          <p className="mt-1">{CREDIT}</p>
        </div>
      </footer>
    </>
  );
}

export function PageTitle({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid gap-x-16 gap-y-4 pt-9 pb-8 md:grid-cols-[7fr_5fr] md:items-end md:pt-14 md:pb-10">
      <h1 className="text-[clamp(2.2rem,4.6vw,3.5rem)] leading-[1.06]">{title}</h1>
      <div className="max-w-[46ch] text-[1.08rem] text-soft">{children}</div>
    </div>
  );
}

export function LoadError({ what, retry }: { what: string; retry: () => void }) {
  return (
    <div role="alert" className="border-y border-rule py-8">
      <p className="font-display text-[1.35rem] font-medium">{what} did not load.</p>
      <p className="mt-1 mb-4 text-soft">Check your connection, then try again.</p>
      <button type="button" className="btn" onClick={retry}>Try again</button>
    </div>
  );
}
