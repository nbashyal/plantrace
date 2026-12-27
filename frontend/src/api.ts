import {useEffect, useState} from 'react'
import {months, type Metrics, type Result} from './model.ts'

const errors: Record<number, string> = {
  404: 'No plan was found for this month.',
  422: 'Check the question, dates and comparison period.',
  502: 'The investigation could not produce a brief. Check live AI access or try again later.',
  503: 'The service is unavailable or busy. Try again later.',
  504: 'The investigation timed out. Try a more focused question.',
}

async function request<T>(url: string, signal: AbortSignal, body?: object): Promise<T> {
  const response = await fetch(url, {
    signal,
    ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}),
  })
  if (!response.ok) {
    const error = await response.json().catch(() => null)
    if (['tool_calls','model_decisions','evidence_bytes'].includes(error?.termination_reason))
      throw new Error('The investigation reached its limit. Try a narrower question.')
    throw new Error(errors[response.status] ?? 'Check your connection and try again.')
  }
  return response.json()
}

export async function available(signal: AbortSignal) {
  const data = await request<{hosted_insights_available: boolean}>('/capabilities', signal)
  return data.hosted_insights_available === true
}

export function investigate(question: string, month: string, compare: string, cutoff: string, signal: AbortSignal) {
  return request<Result>('/insights', signal, {
    question: question.trim(), month, compare_to: compare || null, cutoff, target: null,
  })
}

function metrics(month: string, compare: string, signal: AbortSignal, details = false) {
  const params = new URLSearchParams({month})
  if (compare) params.set('compare_to', compare)
  if (details) params.set('include_targets', 'true')
  return request<Metrics>('/metrics?' + params, signal)
}

// Each period change mounts a fresh review. Paint the current result before loading trends.
export function useMetrics(month: string, compare: string) {
  const [current, setCurrent] = useState<Metrics>()
  const [history, setHistory] = useState<Record<string, Metrics>>({})
  const [error, setError] = useState('')
  const [attempt, retry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    const {signal} = controller
    async function load() {
      const result = await metrics(month, compare, signal, true)
      if (signal.aborted) return
      setCurrent(result)
      const i = months.indexOf(month)
      const prior = new Set([compare, ...months.slice(Math.max(0, i - 5), i).reverse()])
      const rows: Record<string, Metrics> = {[month]: result}
      for (const key of prior) {
        if (signal.aborted) return
        if (!key) continue
        try {
          rows[key] = await metrics(key, '', signal)
        } catch {
          // A missing trend point must not erase the selected month's data.
        }
      }
      if (!signal.aborted) setHistory(rows)
    }
    load().catch(e => { if (!signal.aborted) setError(e.message) })
    return () => controller.abort()
  }, [month, compare, attempt])
  return {current, history, error, reload: () => { setError(''); retry(attempt + 1) }}
}
