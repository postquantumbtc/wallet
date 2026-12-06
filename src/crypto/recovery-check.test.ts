import assert from 'node:assert/strict';
import test from 'node:test';
import { recoveryWords } from './qbitcoin';
import { answersMatch, makeRecoveryCheck } from './recovery-check';

test('three distinct positions each offer the correct word exactly once, including repeated words', () => {
  for (const seed of [new Uint8Array(32), Uint8Array.from({ length: 32 }, (_, i) => i)]) {
    const words = recoveryWords(seed).split(' ');
    const questions = makeRecoveryCheck(words);
    assert.equal(questions.length, 3);
    assert.equal(new Set(questions.map(q => q.position)).size, 3);
    for (const { position, options } of questions) {
      assert.ok(position >= 1 && position <= words.length);
      assert.equal(options.length, 3);
      assert.equal(new Set(options).size, 3);
      assert.ok(options.includes(words[position - 1]));
    }
    const answers = questions.map(q => words[q.position - 1]);
    assert.ok(answersMatch(words, questions, answers));
    assert.equal(answersMatch(words, questions, answers.slice(0, 2)), false);
    const wrong = questions[0].options.find(option => option !== answers[0])!;
    assert.equal(answersMatch(words, questions, [wrong, ...answers.slice(1)]), false);
  }
});
