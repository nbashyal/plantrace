import {useEffect, useState} from 'react'
import {months, type Metrics} from './model.ts'

const errors: Record<number, string> = {
  404: 'No plan was found for this month.',
  503: 'The service is unavailable or busy. Try again later.',
}

async function request<T>(url: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(url, {signal})
  if (!response.ok) {
    throw new Error(errors[response.status] ?? 'Check your connection and try again.')
  }
  return response.json()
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
