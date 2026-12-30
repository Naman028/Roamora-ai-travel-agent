import Link from "next/link";

/** Required by the providers: visible in the app, not only in the documentation. See THIRD_PARTY_NOTICES.md. */
export function Credits() {
  return (
    <footer className="credits">
      Weather data provided by{" "}
      <a href="https://openweathermap.org/" target="_blank" rel="noopener noreferrer">
        OpenWeather<span className="visually-hidden"> (opens in a new tab)</span>
      </a>
      . Built with Llama. <Link href="/privacy">Privacy</Link>
    </footer>
  );
}
