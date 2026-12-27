// Frozen baseline: latest of event occurrence, event revision and work-item
// revision dates in UTC. Import timestamps don't describe GitHub activity.
export const latestDay = '2026-04-29'
export type When = 'latest' | 'end' | 'custom'

export const displayDay = (day: string) => new Date(day.slice(0,10) + 'T00:00:00Z')
  .toLocaleDateString('en-US',{year:'numeric',month:'long',day:'numeric',timeZone:'UTC'})

const pad = (n: string) => n.padStart(2,'0')
const monthNames = 'January February March April May June July August September October November December'.toLowerCase().split(' ')

export function parseDay(input: string) {
  const text = input.trim()
  const us = /^(\d{1,2})\/(\d{1,2})\/(\d{4})$/.exec(text)
  const named = /^([a-z]+)\s+(\d{1,2}),?\s+(\d{4})$/i.exec(text)
  let day = text
  if (us) day = us[3] + '-' + pad(us[1]) + '-' + pad(us[2])
  if (named) {
    const index = monthNames.findIndex(m => [m,m.slice(0,3)].includes(named[1].toLowerCase()))
    day = named[3] + '-' + pad(String(index+1)) + '-' + pad(named[2])
  }
  if (!/^\d{4}-\d\d-\d\d$/.test(day) || day < '0001-01-01' || day > '9999-12-30') return null
  const date = new Date(day + 'T00:00:00Z')
  return !isNaN(date.getTime()) && date.toISOString().startsWith(day) ? day : null
}

export function investigationDay(month: string, when: When, custom: string) {
  if (when === 'custom') return parseDay(custom)
  if (when === 'latest') return latestDay
  const date = new Date(month + '-01T00:00:00Z')
  date.setUTCMonth(date.getUTCMonth()+1,0)
  return date.toISOString().slice(0,10)
}

// The manager chooses an inclusive day. The API uses an exclusive instant.
export function cutoffFor(day: string) {
  const date = new Date(day + 'T00:00:00Z')
  date.setUTCDate(date.getUTCDate()+1)
  return date.toISOString().replace('.000Z','Z')
}

export function resultDay(cutoff: string) {
  return new Date(Date.parse(cutoff)-1).toISOString().slice(0,10)
}
