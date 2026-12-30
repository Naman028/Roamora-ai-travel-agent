import type { Metadata } from "next";
import Link from "next/link";
export const metadata: Metadata = { title: "Privacy — Roamora AI" };

/** Describes what the code does. Keep it in step with proxy.ts, backend/PROVIDERS.md and the database tables. */
export default function PrivacyPage() {
  const operator = process.env.ROAMORA_OPERATOR?.trim();
  return <main className="page-state"><article className="state-card privacy">
    <h1>Privacy</h1>
    <h2>Who is responsible</h2>
    {operator ? <p className="privacy__operator">{operator}</p>
      : <p><strong>This is a test version.</strong> Its operator has not entered a name and contact yet. Please do not use it for real trips or personal details.</p>}
    <h2>Without an account</h2>
    <p>Your messages go to our server, where our own language model answers them. They are not stored, and they are gone when you close the page.
      To protect the service, it counts requests per network address for a short time.</p>
    <h2>With an account</h2>
    <p>We store your name, email address and password (only in protected form) at the sign-in service Supabase, and the chats, trips and day plans that you save in our database. They stay until you delete them.
      What you write to the assistant beside a day plan is only kept in the memory of the server, for up to half an hour.
      Cookies are used only to keep you signed in.</p>
    <h2>Who else receives data</h2>
    <ul>
      <li><strong>OpenStreetMap</strong> sends the map pictures straight to your browser. It sees your network address and the part of the map you look at.</li>
      <li><strong>Wikipedia and Wikimedia Commons</strong> send texts and pictures of your destinations and the places of a trip straight to your browser. They see your network address and these names.</li>
      <li><strong>OpenWeather, OpenStreetMap search, Ticketmaster and a hotel service</strong> can be asked by our server for places, weather, events and hotels. They receive the place, dates or search words, not your name or network address.</li>
    </ul>
    <h2>Your choices</h2>
    <p>“Delete all my data” in the menu removes all your chats, trips and plans at once. The sign-in account itself remains; ask the operator to delete it.
      You can also ask what is stored about you, have it corrected, or complain to a data protection authority.</p>
    <Link href="/">Back to Roamora</Link>
  </article></main>;
}
