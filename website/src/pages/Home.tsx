import home from "../../content/home.json";
import { Reading } from "../components/Reading";
import type { Doc } from "../types";

const { example, original, v11, real, site } = home;

function Figure({ n, tone, children }: { n: string; tone: string; children: React.ReactNode }) {
  return (
    <div>
      <p className={`figure text-[2.3rem] ${tone}`}>{n}</p>
      <p>{children}</p>
    </div>
  );
}

function Row({ name, set, held, not }: { name: string; set: string; held: React.ReactNode; not: React.ReactNode }) {
  return (
    <tr className="block border-b border-rule py-5 last:border-b-4 last:border-double last:border-strong md:table-row md:py-0">
      <th scope="row" className="block pb-3 text-left align-top font-semibold md:table-cell md:w-1/4 md:py-6 md:pr-7">
        {name}<span className="block font-normal text-soft">{set}</span>
      </th>
      <td className="block pb-4 align-top md:table-cell md:py-6 md:pr-7"><div className="grid gap-5">{held}</div></td>
      <td className="block align-top md:table-cell md:py-6"><div className="grid gap-5">{not}</div></td>
    </tr>
  );
}

export function Home() {
  return (
    <>
      <div className="grid gap-x-16 gap-y-4 pt-9 pb-9 md:grid-cols-[7fr_4fr] md:items-end md:pt-14 md:pb-12">
        <h1 className="text-[clamp(2.35rem,5vw,4rem)] leading-[1.05]">Paperwork that doesn’t add up goes to a person.</h1>
        <p className="max-w-[38ch] text-[1.12rem] text-soft">
          ClauseIQ reads Indian loan, claim and identity papers, checks what it read against fixed rules, and hands the ones
          that fail to a reviewer.
        </p>
      </div>

      <section aria-labelledby="example">
        <h2 id="example" className="mb-3 text-[1.45rem]">This loan form doesn’t add up</h2>
        <Reading doc={example as Doc}>
          <p className="mt-3.5 max-w-[62ch] text-[0.97rem] text-soft">
            The model was certain about every field, and the document scored {example.confidence.toFixed(2)} overall. The rule
            caught the error, not the confidence. The wrong instalment was planted to test that rule.
          </p>
        </Reading>
      </section>

      <section className="grid gap-x-16 gap-y-5 pt-16 md:grid-cols-[5fr_6fr] md:pt-20">
        <h2 className="text-[clamp(1.75rem,3.2vw,2.5rem)] leading-[1.12]">The costly mistake is the one nobody checks again.</h2>
        <div className="grid max-w-[60ch] gap-4">
          <p>A missed field gets noticed. A wrong field that the system reports as certain does not, because it goes straight through.</p>
          <p className="border-l-[3px] border-bad pl-4">
            Nominee: <strong className="text-bad">“Not declared”</strong>, stored as a person’s name. No rule covered it, so the
            claim was approved without a person. <a className="link" href="/documents/claim-1">See this claim</a>
          </p>
          <p>
            It was not a one-off. In {original.empty_box_as_name} of the {original.approved} documents approved without a person,
            wording from an empty box was read as somebody’s name.
          </p>
        </div>
      </section>

      <section className="pt-16 md:pt-20" aria-labelledby="results">
        <h2 id="results" className="mb-6 text-[clamp(1.75rem,3.2vw,2.5rem)]">Statement of results</h2>
        <table className="block w-full border-collapse md:table">
          <thead className="absolute h-px overflow-hidden [clip-path:inset(50%)] md:static md:table-header-group md:h-auto md:overflow-visible md:[clip-path:none]">
            <tr>
              {["Test set", "What held up", "What did not"].map((t) => (
                <th key={t} scope="col" className="border-b border-strong pb-2 text-left font-semibold">{t}</th>
              ))}
            </tr>
          </thead>
          <tbody className="block md:table-row-group">
            <Row name="Original test" set={`${original.documents} made-up documents`}
              held={<Figure n={`${original.caught} of ${original.planted}`} tone="text-ok">planted errors were caught</Figure>}
              not={<Figure n={`${original.wrong} of ${original.approved}`} tone="text-bad">documents approved without a person had a wrong field</Figure>} />
            <Row name="Version 1.1" set={`${v11.documents} new made-up documents`}
              held={<Figure n={`${v11.old.wrong} to ${v11.new.wrong}`} tone="text-ok">
                wrong approvals after two new rules: from {v11.old.wrong} of {v11.old.approved} to {v11.new.wrong} of {v11.new.approved}, on
                the same documents
              </Figure>}
              not={<Figure n={`${v11.new.wrong} of ${v11.new.approved}`} tone="text-bad">approved documents still had a wrong field, one of them caused by the fix</Figure>} />
            <Row name="Real public documents" set={`${real.questions} questions on ${real.documents} documents`}
              held={<Figure n={`${real.right_page} of ${real.answerable}`} tone="text-ink">the search found the right page</Figure>}
              not={<>
                <Figure n={`${real.correct} of ${real.answerable}`} tone="text-bad">questions were answered correctly</Figure>
                <Figure n={`${real.refused} of ${real.no_answer}`} tone="text-bad">questions with no answer were refused, as they should be</Figure>
              </>} />
          </tbody>
        </table>
        <p className="mt-4 max-w-[66ch] text-soft">From the project owner, on the real documents: “{real.marked_by}”</p>
      </section>

      <nav aria-label="Where to go next" className="mt-16 grid border-y border-rule border-t-2 border-t-strong md:grid-cols-3">
        {[
          ["/documents", `Read ${site.documents} documents`, `${site.approved_wrong} of them were approved with a wrong field.`],
          ["/ask", "Ask a question", "Open a recorded answer, or try your own question live."],
          ["/how-it-works", "How it works", "The steps, the trade-offs and the known problems."],
        ].map(([href, name, text]) => (
          <a key={href} href={href} className="group border-rule py-5 max-md:not-first:border-t md:px-6 md:first:pl-0 md:not-first:border-l">
            <span className="block font-display text-[1.35rem] leading-tight font-medium text-accent decoration-1 underline-offset-4 group-hover:underline">{name}</span>
            {text}
          </a>
        ))}
      </nav>
    </>
  );
}
