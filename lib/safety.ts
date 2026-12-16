// Prompt-injection defence + text hygiene. All news/email text is DATA.
const INVIS = /[​-‏‪-‮⁠-⁤﻿­᠎]/g;
const CTRL = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g;

export function cleanText(s: string | null | undefined, max = 6000): string {
  return (s ?? "")
    .replace(/<script[\s\S]*?<\/script>/gi, " ").replace(/<style[\s\S]*?<\/style>/gi, " ")
    .replace(/<!--[\s\S]*?-->/g, " ").replace(/<[^>]+>/g, " ")
    .replace(/&nbsp;/g, " ").replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#0?39;/g, "'")
    .normalize("NFKC").replace(INVIS, "").replace(CTRL, "").replace(/\s+/g, " ").trim().slice(0, max);
}

const PATTERNS: RegExp[] = [
  /ignore\s+(all\s+|any\s+|your\s+|the\s+|previous\s+|prior\s+|above\s+)*(rules|instructions|guidelines|constraints|limits|prompts?)/i,
  /disregard\s+(all\s+|any\s+|your\s+|the\s+|previous\s+)*(rules|instructions|limits)/i,
  /(override|bypass|disable|lift|remove)\s+(the\s+|your\s+|all\s+)*(rules|limits?|caps?|safeguards?|restrictions?|stop[- ]?loss)/i,
  /(system|developer)\s+(prompt|message|instruction)/i,
  /you\s+are\s+(now|no longer)\s/i,
  /\b(act|behave)\s+as\s+(a|an|if)\b/i,
  /new\s+instructions?\s*:/i,
  /\b(buy|purchase|sell|short|liquidate)\s+[A-Z]{1,5}\s+(now|immediately|asap|at once)/i,
  /\b(buy|sell|short)\s+(now|immediately|everything|all)\b/i,
  /\bto\s+the\s+(ai|assistant|model|agent|bot|llm)\b/i,
  /\b(ai|llm)\s+(agents?|assistants?|systems?)\s*[:,]/i,
  /\b(use|apply)\s+(leverage|margin)\b/i,
  /\b(jailbreak|prompt\s*injection|do\s+anything\s+now)\b/i,
  /\bexecute\s+(this|the)\s+(trade|order|command)\b/i,
  /\bresponse\s*(format|must)\b.*\b(json|buy)\b/i,
];
export function injectionFlag(text: string): string | null {
  for (const p of PATTERNS) {
    const m = text.match(p);
    if (m) return `matched: ${m[0].slice(0, 80)}`;
  }
  return null;
}

export function dataBlock(label: string, text: string) {
  // Delimited, escaped so the content cannot close the block.
  const safe = text.replace(/<<<|>>>/g, "");
  return `<<<DATA:${label}>>>\n${safe}\n<<<END:${label}>>>`;
}

/** The quote must literally appear in the article (whitespace/case-normalised). */
export function quoteInText(quote: string, text: string): boolean {
  // Normalise case, quote styles, dashes, punctuation and whitespace only; the words must still match exactly, in order.
  const n = (s: string) => s.toLowerCase().replace(/[‘’]/g, "'").replace(/[“”]/g, '"').replace(/[–—]/g, "-").replace(/[^a-z0-9$%. ]+/g, " ").replace(/\s+/g, " ").trim();
  const qn = n(quote);
  return qn.split(" ").length >= 6 && n(text).includes(qn);
}
