const DOCS = 'https://github.com/aarjunsrinivasan/breakfix/blob/main/docs/writing-a-pack.md'

/** The five things a pack needs, so a visitor knows how to test their own app. */
export function TryYourOwn({ pack }: { pack: string }) {
  return (
    <section className="card">
      <header className="card-head">
        <h3>Test your own app</h3>
      </header>
      <p className="muted small">
        Everything domain-specific lives in a <strong>pack</strong>. The harness, the agents' runtime, the grader and
        this dashboard never change. {pack && <>This instance runs the <code>{pack}</code> pack.</>}
      </p>
      <ol className="recipe small">
        <li>
          <strong>Your app</strong> and a backend it depends on, with an admin endpoint that can switch on realistic
          changes (a renamed field, a shorter token lifetime).
        </li>
        <li>
          <strong>Scenarios</strong> (YAML): which change to switch on, the requests that reproduce the symptom, and
          the ticket text a user would write.
        </li>
        <li>
          <strong>Hidden tests</strong> that fail on the shipped code and pass once the bug is fixed, plus one
          reference patch per scenario so the benchmark can check itself.
        </li>
        <li>
          <strong>Specialist agents</strong> (YAML): a debugger with read-only tools for your domain, with explicit
          allowlists.
        </li>
        <li>
          One <strong>Python class</strong> that wires these together, registered as an entry point.
        </li>
      </ol>
      <a className="link small" href={DOCS} target="_blank" rel="noreferrer">
        Writing a pack, step by step ↗
      </a>
    </section>
  )
}
