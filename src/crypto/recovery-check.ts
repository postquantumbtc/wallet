import { wordlist } from '@scure/bip39/wordlists/english.js';

export type WordQuestion = { position: number; options: string[] };

function draw<T>(items: readonly T[], count: number): T[] {
  const pool = [...items];
  const random = new Uint32Array(1);
  return Array.from({ length: count }, () => {
    const range = 2 ** 32;
    const limit = range - range % pool.length;
    do { crypto.getRandomValues(random); } while (random[0] >= limit);
    return pool.splice(random[0] % pool.length, 1)[0];
  });
}

export function makeRecoveryCheck(words: readonly string[]): WordQuestion[] {
  if (words.length < 3) throw new RangeError('At least three recovery words are required.');
  const distinct = [...new Set(words)];
  const candidates = distinct.length >= 3 ? distinct : wordlist;
  return draw(words.map((_, index) => index), 3).map(index => {
    const word = words[index];
    const alternatives = draw(candidates.filter(candidate => candidate !== word), 2);
    return { position: index + 1, options: draw([word, ...alternatives], 3) };
  });
}

export function answersMatch(words: readonly string[], questions: WordQuestion[], answers: string[]): boolean {
  return questions.length === 3 && answers.length === questions.length &&
    questions.every(({ position }, i) => answers[i] === words[position - 1]);
}
