export function BotAvatar({ small = false }: { small?: boolean }) {
  return (
    <span className={small ? "bot-avatar bot-avatar--small" : "bot-avatar"} aria-hidden="true">
      <svg viewBox="0 0 64 64">
        <path d="M20 64c0-9 5-14 12-14s12 5 12 14Z" fill="#fff" stroke="#b9cdd6" strokeWidth="1.5" />
        <rect x="6" y="26" width="8" height="15" rx="4" fill="#0b8f9c" />
        <rect x="50" y="26" width="8" height="15" rx="4" fill="#0b8f9c" />
        <rect x="10" y="13" width="44" height="40" rx="19" fill="#fff" stroke="#c4d6de" strokeWidth="1.5" />
        <rect x="15" y="21" width="34" height="25" rx="11.5" fill="#0d1a26" />
        <path d="M20 25c5-3 15-3 21-1" fill="none" stroke="#fff" strokeOpacity=".28" strokeWidth="2" strokeLinecap="round" />
        <rect x="22" y="28" width="6" height="10" rx="3" fill="#4df3f7" />
        <rect x="36" y="28" width="6" height="10" rx="3" fill="#4df3f7" />
      </svg>
    </span>
  );
}
