export const displayDay = (day: string) => new Date(day.slice(0,10) + 'T00:00:00Z')
  .toLocaleDateString('en-US',{year:'numeric',month:'long',day:'numeric',timeZone:'UTC'})
