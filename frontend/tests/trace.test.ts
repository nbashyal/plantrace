import test from 'node:test'
import assert from 'node:assert/strict'
import {investigationJSON, type Result} from '../src/model.ts'
import saved from '../src/september.json' with {type:'json'}

test('recorded export preserves measurements without inventing activity or termination', () => {
  const data = JSON.parse(investigationJSON(saved.question, saved.result as Result))
  assert.deepEqual(data, {question:saved.question, ...saved.result, trace:null, termination_reason:null})
  assert.equal('trace' in saved.result, false)
})

test('download includes the public investigation and omits unrelated response fields', () => {
  const trace: Result['trace'] = {budget:{max_tool_calls:4, max_model_decisions:5, max_graph_depth:2,
    deadline_seconds:30, max_evidence_bytes:65536}, steps:[], max_depth:null,
    resolution:'insufficient_evidence', termination_reason:'finished', cited_aliases:[]}
  const result: Result = {scope:saved.result.scope, evidence:[], termination_reason:'finished',
    brief:{resolution:'insufficient_evidence',summary:null,hypothesis:null,limitations:['Unknown'],
      observations:[],recommended_actions:[]}, metadata:{...saved.result.metadata,tool_calls:0,model_decisions:1}, trace}
  const extra = {...result, instructions:'private', decisions:['private']}
  assert.deepEqual(JSON.parse(investigationJSON('Why?', extra)), {question:'Why?', ...result})
})
