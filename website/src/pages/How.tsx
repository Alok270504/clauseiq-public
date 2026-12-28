import settings from "../../content/settings.json";
import home from "../../content/home.json";
import { PageTitle } from "../components/Layout";
import { model, search } from "../live";

const { original, v11, real } = home;
const weight = (n: number) => `${Math.round(n * 100)}%`;

const STEPS: [string, string][] = [
  ["Read the page", "Use the PDF’s own text. If it is a scan, read the picture with OCR."],
  ["Hide Aadhaar numbers", "Keep only the last four digits, in the text and in the picture."],
  ["Name the type", "Loan, claim or identity paper. Keyword rules first, the model only if unsure."],
  ["Pull out the fields", "The local model fills in a fixed form, with the line it read each value from."],
  ["Check each field", "Fixed rules look for things that cannot be right."],
  ["Score it", "Blend the model’s certainty, the rules and the scan quality."],
];

function Pipeline() {
  return (
    <figure>
      <ol className="grid md:grid-cols-6">
        {STEPS.map(([name, text], i) => (
          <li key={name} className="relative border-l-2 border-strong pb-6 pl-6 md:border-t-2 md:border-l-0 md:pt-6 md:pr-5 md:pb-0 md:pl-0">
            <span aria-hidden="true" className="absolute top-1 -left-[9px] h-4 w-4 rounded-full border-2 border-strong bg-paper md:-top-[9px] md:left-0" />
            <h3 className="text-[1.15rem] leading-tight"><span className="sr-only">Step {i + 1}: </span>{name}</h3>
            <p className="mt-1 text-[0.97rem] leading-snug">{text}</p>
          </li>
        ))}
      </ol>
      <div className="grid gap-3 border-l-2 border-strong pb-1 pl-6 md:mt-7 md:grid-cols-2 md:gap-6 md:border-l-0 md:pl-0">
        <p className="border-l-[5px] border-ok py-1 pl-4"><strong className="figure block text-[1.35rem] text-ok">Approved</strong>No rule failed, and the score is {settings.review_threshold.toFixed(2)} or more. Nobody looks.</p>
        <p className="border-l-[5px] border-warn py-1 pl-4"><strong className="figure block text-[1.35rem] text-warn">Sent to review</strong>Any rule failed, the score is lower, or something could not be read. A person sees the page beside the fields.</p>
      </div>
      <p className="mt-5 border-t border-rule pt-3 text-soft">What a reviewer decides, and why, is written to the audit log.</p>
    </figure>
  );
}

function Box({ name, children }: { name: string; children: React.ReactNode }) {
  return <li className="border border-rule bg-sheet px-4 py-3"><strong className="block">{name}</strong><span className="text-[0.97rem]">{children}</span></li>;
}

function MacAndWebsite() {
  return (
    <figure aria-labelledby="split">
      <div className="grid md:grid-cols-[1fr_11rem_1fr]">
        <section className="border-2 border-strong p-5" aria-label="On my Mac">
          <h3 className="text-[1.35rem]">On my Mac</h3>
          <p className="mb-4 text-soft">Documents are read here. They are not sent to an online service.</p>
          <ul className="grid gap-2.5">
            <Box name="Documents">Made-up samples, and the real public PDFs used for one test.</Box>
            <Box name="ClauseIQ, in Python">The steps above, the review screens and a FastAPI service.</Box>
            <Box name={`${settings.model}, run by Ollama`}>The language model. It runs on this machine.</Box>
            <Box name="One SQLite file">The review queue and the audit log.</Box>
          </ul>
        </section>
        <div className="flex flex-col items-center justify-center px-3 py-5 text-center">
          <svg viewBox="0 0 24 60" className="h-14 w-6 md:hidden" aria-hidden="true"><path d="M12 0v52M4 44l8 10 8-10" fill="none" stroke="var(--strong)" strokeWidth="2" /></svg>
          <svg viewBox="0 0 150 24" className="hidden h-6 w-full md:block" aria-hidden="true"><path d="M0 12h142M132 4l12 8-12 8" fill="none" stroke="var(--strong)" strokeWidth="2" /></svg>
          <p className="mt-2 text-[0.97rem]"><strong>One way only.</strong> A script copies listed results, with numbers and names covered.</p>
        </div>
        <section className="border-2 border-accent p-5" aria-label="The public website">
          <h3 className="text-[1.35rem]">The public website</h3>
          <p className="mb-4 text-soft">Recorded results, and two things to try live. No way back to my Mac.</p>
          <ul className="grid gap-2.5">
            <Box name="Finished pages, in React">Plain files, made before they are uploaded.</Box>
            <Box name="One Cloudflare Worker">Serves the pages and a small API. It looks up recorded results, and passes live requests on.</Box>
            <Box name="Recorded data">{home.site.documents} documents, {home.site.recorded_questions} answers, the test results and the {home.site.summaries} summaries.</Box>
            <Box name="Live models, run by Cloudflare">{model.name} and {search.name}. Used only when you ask, within a daily limit.</Box>
            <Box name="Your browser">This site does not track you or store what you type.</Box>
          </ul>
        </section>
      </div>
      <figcaption id="split" className="mt-3 text-soft">My Mac and the website are separate. The website keeps working when the Mac is off.</figcaption>
    </figure>
  );
}

const HOOD: [string, React.ReactNode][] = [
  ["Local language model", <>{settings.model} runs through Ollama on my Mac. It must answer in a fixed form, which keeps its output usable, and it took {settings.mean_seconds} seconds a document on average.</>],
  ["Embeddings and keyword search", <>For questions, a small model ({settings.embed_model}) finds text with a similar meaning, and BM25 finds text with the same words. The two rankings are merged, and the top {settings.excerpts} passages go to the language model.</>],
  ["OCR and computer vision", <>Tesseract reads scanned pages. Image processing then finds slanted lines, boxes and QR codes, so that Aadhaar numbers can be covered in the picture as well as the text.</>],
  ["Validation rules", <>Ordinary code, not AI. It checks things like the loan instalment against the amount, rate and term, the format of PAN and IFSC codes, the Aadhaar checksum, expired papers, and dates in the wrong order.</>],
  ["Confidence scoring", <>Each field’s score is {weight(settings.weights.llm_confidence)} the model’s own certainty, {weight(settings.weights.validator)} the rules and {weight(settings.weights.ocr_quality)} scan quality. In the original test the score did not flag a single wrong approval. The rules did the catching.</>],
  ["SHA-256 and the audit log", <>Every entry in the log carries a SHA-256 fingerprint of itself and of the entry before it, so a later change shows up. The database also refuses edits and deletions. This reveals tampering. It cannot stop someone who controls the whole file from rebuilding it.</>],
  ["FastAPI", <>A Python service on my Mac that lets other programs use the same steps as the review screens. It answers only to that Mac, and it is not the API behind this website.</>],
  ["React and the Cloudflare Worker", <>This site is written in React and TypeScript and turned into finished pages before upload. A single Cloudflare Worker serves them, with an API that looks up recorded results.</>],
  ["Live models", <>When you try something live, the Worker finds the two summaries closest to your question with {search.name}, and gives them to {model.name}, which must name the text it used. The same model reads the sample pages. Cloudflare runs both. Neither is the model tested on my Mac.</>],
  ["Limits on live use", <>One small counter holds the units used today and a count for each scrambled visitor address, and is emptied every day. If the limit is reached or a model fails, the site shows recorded results instead.</>],
];

const CHOICES: [string, string][] = [
  ["Local, not hosted", "Documents stay on one machine and there is no fee per document. The price is a smaller, slower model. It was not compared with a hosted one."],
  ["A failed rule always wins", "Any failed rule sends the document to a person, whatever the score. That means more checking, and fewer confident mistakes."],
  ["Hide early, for good", "Aadhaar numbers are cut to four digits before anything is saved, so nobody can look one up later, including a reviewer who wants to."],
  ["Refuse, not guess", "The question system is told to say when the text does not hold an answer. On real documents it did not always listen."],
  ["Keep every answer", "Each model answer is saved with the model, prompt and settings that produced it, so a result can be traced and replayed."],
  ["No uploads on the website", "Nobody can send a real identity paper to it. The live model reads only the sample pages. The price is that you cannot try a document of your own."],
  ["A different model for live use", "The website needs no Mac to stay up. The price is that a live answer says nothing about how well the system on my Mac works."],
];

const PROBLEMS: string[] = [
  `The name check ignores word order, and accepts a name with a part missing. Most of the ${v11.new.wrong} wrong approvals left in version 1.1 are names.`,
  `The confidence score is not a safety net. All ${original.wrong} wrong approvals in the original test scored ${original.lowest_wrong_score.toFixed(2)} or more.`,
  "The evidence threshold does not work on real documents. It let through every question, including those with no answer.",
  `The search missed the needed fact in ${real.search_missed} of ${real.search_missed + real.model_misread} failed answers on real documents.`,
  "The model misreads tables and mixes up similar numbers, and sometimes cites text it was never shown.",
  "Hindi and Telugu barely work. Keyword search ignores both scripts.",
  "The made-up documents are tidier than real ones, so real papers would do worse than these results.",
];

function Heading({ children }: { children: string }) {
  return <h2 className="mt-16 mb-6 text-[clamp(1.75rem,3.2vw,2.5rem)] leading-[1.12] md:mt-20">{children}</h2>;
}

export function How() {
  return (
    <>
      <PageTitle title="How it works">
        <p>Six steps on one computer, then a decision: approve the document, or send it to a person.</p>
      </PageTitle>
      <h2 className="sr-only">The steps</h2>
      <Pipeline />

      <Heading>My Mac, and this website</Heading>
      <MacAndWebsite />

      <Heading>What’s under the hood</Heading>
      <p className="mb-6 max-w-[66ch] text-[1.08rem]">
        All the models are pretrained. I did not train any of them. ClauseIQ is not in production, and it has not been tested at scale.
      </p>
      <dl className="border-t-2 border-strong">
        {HOOD.map(([name, text]) => (
          <div key={name} className="grid gap-x-12 gap-y-1 border-b border-rule py-4 md:grid-cols-[4fr_8fr]">
            <dt className="font-display text-[1.2rem] leading-snug font-medium">{name}</dt>
            <dd className="max-w-[66ch]">{text}</dd>
          </div>
        ))}
      </dl>

      <Heading>The main choices, and what they cost</Heading>
      <dl className="grid gap-x-14 gap-y-7 md:grid-cols-2">
        {CHOICES.map(([name, text]) => (
          <div key={name}><dt className="font-display text-[1.2rem] font-medium">{name}</dt><dd className="mt-1 max-w-[52ch]">{text}</dd></div>
        ))}
      </dl>

      <Heading>Known problems</Heading>
      <ul className="border-t-2 border-strong">
        {PROBLEMS.map((p) => <li key={p} className="border-b border-rule py-3"><span className="block max-w-[78ch]">{p}</span></li>)}
      </ul>
      <p className="mt-5"><a className="link" href="/results">See the results behind these</a></p>
    </>
  );
}
