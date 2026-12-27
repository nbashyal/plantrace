import test from 'node:test'
import assert from 'node:assert/strict'
import {change, composition, nameOf, percent, points, summary, type Month, type Metrics} from '../src/model.ts'

const m = {month:'2025-09-01', status:'available', total_rows:56, checked_rows:15,
  non_deferred_rows:37, checked_non_deferred_rows:15, deferred_rows:19, non_deferred_completion_rate:15/37} as Month

test('composition partitions observations including checked deferred and no data', () => {
  assert.deepEqual(composition(m), {checked:15, unchecked:22, deferred:19, total:56})
  assert.deepEqual(composition({...m, deferred_rows:56, non_deferred_rows:0, checked_non_deferred_rows:0}),
    {checked:0, unchecked:0, deferred:56, total:56})
  assert.deepEqual(composition({...m, total_rows:0, deferred_rows:0, checked_non_deferred_rows:0, non_deferred_rows:0}),
    {checked:0, unchecked:0, deferred:0, total:0})
  assert.equal(composition({...m, status:'missing_plan'}), null)
  assert.equal(composition({...m, checked_non_deferred_rows:null}), null)
})

test('rates, percentage points and unknown coverage are distinct', () => {
  assert.equal(percent(15/56),'26.8%')
  assert.equal(points(change(15/56,55/106)),'-25.1 pp')
  assert.equal(percent(0),'0.0%')
  assert.equal(percent(null),'—')
  assert.equal(change(0,null),null)
  assert.equal(nameOf('2025-09-01'),'September 2025')
})

test('summary reflects the actual period and available comparison', () => {
  const comparison = {baseline:{month:'2025-08-01',status:'available',total_rows:106,checked_rows:55},
    overall_completion_rate_delta_pp:change(15/56,55/106)}
  const [headline, body] = summary({metrics:m, comparison} as Metrics)
  assert.match(headline,/fell 25.1 percentage points/)
  assert.match(body,/55 of 106 in August/)
  assert.doesNotMatch(summary({metrics:m, comparison:null} as Metrics)[1],/August/)
})
