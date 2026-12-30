export const PASSWORD_MIN = 12;
export const PASSWORD_MAX = 128;

/** Parts that guessing programs try first. They do not count towards a good password. */
const EASY = /p[a@]ssw[o0]rd|passwort|qwert[yz]?|asdfgh?|yxcvbn?|zxcvbn?|letmein|welcome|willkommen|iloveyou|admin|login|dragon|monkey|football|roamora|(?:19|20)\d\d|0?123456789|12345678?|123456?|1234|987654?|abcdef?|abc|(.)\1{2,}/gi;
const LEFT_CHARACTERS = 6, LEFT_DIFFERENT = 5;

/** The rules for a new password. The form shows them and the server enforces them. Without `person` nothing is known about the user yet. */
export function passwordRules(password: string, person?: { name: string; email: string }): { label: string; met: boolean }[] {
  const lower = password.toLowerCase();
  const own = !person ? [] : [...person.name.split(/\s+/), ...person.email.split("@")[0].split(/[._+-]/)].map((part) => part.toLowerCase()).filter((part) => part.length >= 4);
  const left = lower.replace(EASY, "");
  return [
    { label: `At least ${PASSWORD_MIN} characters`, met: password.length >= PASSWORD_MIN },
    { label: "No common words or patterns, such as “password” or “1234”", met: left.length >= LEFT_CHARACTERS && new Set(left).size >= LEFT_DIFFERENT },
    ...(person ? [{ label: "Not your name or email", met: password.length > 0 && !own.some((part) => lower.includes(part)) }] : []),
  ];
}
