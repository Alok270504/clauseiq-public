/** What the recorded data looks like. The shapes are written by scripts/build_data.py. */
import type documents from "../content/documents.json";
import type questions from "../content/questions.json";
import type results from "../content/results.json";

export type Outcome = "approved" | "approved_wrong" | "review";
export type Status = "pass" | "fail" | "not_applicable";
export type Results = typeof results;
export type Field = Omit<(typeof documents)[number]["fields"][number], "box" | "status" | "should_be"> & {
  box: number[] | null;
  status: string;
  should_be: string | null;
};
export type Doc = Omit<(typeof documents)[number], "fields" | "outcome"> & { fields: Field[]; outcome: string };
export type DocSummary = Omit<Doc, "fields"> & { fields: number; wrong_fields: number };
type Question = (typeof questions)["questions"][number];
export type QuestionSummary = Pick<Question, "id" | "question" | "refused">;
export type Excerpt = { id: string; similarity: number; cited: boolean; title: string; topic: string; text: string[] };
export type Answer =
  | (Omit<Question, "excerpts" | "refused_by"> & { found: true; refused_by: string | null; excerpts: Excerpt[] })
  | { found: false; message: string };
