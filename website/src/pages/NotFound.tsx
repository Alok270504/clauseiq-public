export function NotFound() {
  return (
    <div className="max-w-[40ch] py-24">
      <h1 className="text-[clamp(2.2rem,4.6vw,3.5rem)] leading-[1.06]">There is no page here.</h1>
      <p className="mt-4 text-[1.1rem]">The address may be mistyped. <a className="link" href="/">Go to the home page</a></p>
    </div>
  );
}
