/** AI disclosure (docs/decisions/ai-disclosure.md): always visible on the player page. */
export default function Disclosure({ station }) {
  return (
    <section className="panel disclosure" aria-labelledby="ai-h">
      <h2 id="ai-h">About this station</h2>
      <p id="disclosure-line">{station.disclosure_line || <b>This station is hosted by an AI radio jockey.</b>}</p>
      <details><summary>How the AI host works</summary><p id="disclosure-page">{station.disclosure_page || ""}</p></details>
    </section>
  );
}
