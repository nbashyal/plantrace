import test from 'node:test'
import assert from 'node:assert/strict'
import {cutoffFor, displayDay, investigationDay, parseDay, resultDay} from '../src/dates.ts'
import saved from '../src/september.json' with {type:'json'}

test('custom input accepts pasted calendar dates and rejects ambiguous or impossible days', () => {
  for (const input of ['2025-11-08',' 11/8/2025 ','November 8, 2025','Nov 8 2025'])
    assert.equal(investigationDay('2025-10','custom',input),'2025-11-08')
  for (const input of ['','2025-02-29','2024-02-30','13/01/2025','11/08/25','2025-11-08T00:00Z','9999-12-31'])
    assert.equal(parseDay(input),null)
  assert.equal(cutoffFor('2025-11-08'),'2025-11-09T00:00:00Z')
})

test('month-end and custom dates use calendar days including leap and year boundaries', () => {
  for (const [day,following] of [['2024-02-29','2024-03-01'],['2025-02-28','2025-03-01'],
    ['2025-12-31','2026-01-01'],['2025-09-30','2025-10-01']]) {
    assert.equal(investigationDay(day.slice(0,7),'end',''),day)
    assert.equal(parseDay(day),day)
    assert.equal(cutoffFor(day),following+'T00:00:00Z')
    assert.equal(resultDay(cutoffFor(day)),day)
  }
})

test('latest includes final frozen work-item revision, independent of planning month', () => {
  for (const month of ['2025-01','2025-11'])
    assert.equal(cutoffFor(investigationDay(month,'latest','')!),'2026-04-30T00:00:00Z')
})

test('October Python early and late dates reproduce the scripted evaluation boundaries', () => {
  assert.equal(cutoffFor('2025-11-07'),'2025-11-08T00:00:00Z')
  assert.equal(cutoffFor('2025-11-25'),'2025-11-26T00:00:00Z')
})

test('recorded September example preserves scope, cited sources and confidence', () => {
  const {scope,brief,evidence,metadata} = saved.result
  assert.deepEqual([scope.month,scope.compare_to],['2025-09-01','2025-08-01'])
  assert.equal(displayDay(resultDay(scope.cutoff)),'November 25, 2025')
  assert.deepEqual([brief.resolution,brief.summary.confidence.score,brief.hypothesis.confidence.score],['partial',4,3])
  const claims = [brief.summary,brief.hypothesis,...brief.observations,...brief.recommended_actions]
  const aliases = new Set(claims.flatMap(c => c.citations).concat(brief.summary.confidence.counterevidence,brief.hypothesis.confidence.counterevidence))
  assert.deepEqual(new Set(evidence.map(e => e.alias)),aliases)
  assert.deepEqual([metadata.tool_calls,metadata.model_decisions,evidence.length],[4,5,11])
})
