/** One square for each document or question, so a bad result takes the room it deserves. */
export function Squares({ right, wrong, refused = 0, what }: { right: number; wrong: number; refused?: number; what: string }) {
  const kinds = [...Array(right).fill("right"), ...Array(wrong).fill("wrong"), ...Array(refused).fill("refused")];
  const label = `${right} right, ${wrong} wrong${refused ? `, ${refused} refused` : ""}, out of ${kinds.length} ${what}`;
  return (
    <div className="squares" role="img" aria-label={label}>
      {kinds.map((kind, i) => <i key={i} data-kind={kind} />)}
    </div>
  );
}

export function SquareKey() {
  const item = (kind: string, name: string) => (
    <li className="flex items-center gap-2"><span className="squares !grid-cols-[18px]" aria-hidden="true"><i data-kind={kind} /></span>{name}</li>
  );
  return (
    <ul className="flex flex-wrap gap-x-6 gap-y-1 text-soft">
      {item("right", "right")}{item("wrong", "wrong")}{item("refused", "refused, though the answer was there")}
    </ul>
  );
}
