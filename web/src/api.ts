export type Verdict = 'met' | 'not_met' | 'unclear'

export type Requirement = {
  id: string
  text: string
  verdict: Verdict
  pending: boolean
  missed: boolean
}

export type CriterionScore = {
  id: string
  name: string
  weight: number
  score: number | null
  no_evidence: boolean
  quote: string
  views: number
}

export type Flag = {
  quote: string
  severity: 'high' | 'medium' | 'low'
  kinds: string[]
  explanation: string
}

export type Candidate = {
  key: string
  name: string
  status: 'ranked' | 'held'
  rank: number | null
  shortlisted: boolean
  total: number
  se: number
  spent_usd: number | null
  requirements: Requirement[]
  criteria: CriterionScore[]
  flags: Flag[]
  questions: { title: string; question: string }[]
  errors: string[]
}

export type Summary = {
  request_id: string
  spent_usd: number
  notes: string[]
  shortlist_size: number
  criteria: { name: string; weight: number }[]
  requirements: string[]
  candidates: Candidate[]
}

export type Run = {
  run_id: string
  state: 'sending' | 'running' | 'done' | 'error'
  request_id: string | null
  canyon_state: string | null
  error: string | null
  elapsed_s: number
  summary: Summary | null
}

export type RunListing = {
  run_id: string
  state: Run['state']
  started: number
  candidates: string[]
  spent_usd: number | null
}

const toBase64 = (file: File) =>
  new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })

async function json<T>(response: Response): Promise<T> {
  const body = await response.json()
  if (!response.ok) throw new Error(body.error ?? `The server answered ${response.status}.`)
  return body as T
}

export async function startRun(resumes: File[], jd: File | null, rubric: File | null) {
  const body = {
    resumes: await Promise.all(resumes.map(async (file) => ({ file_name: file.name, data: await toBase64(file) }))),
    jd_docx: jd ? await toBase64(jd) : null,
    rubric_docx: rubric ? await toBase64(rubric) : null,
  }
  const response = await fetch('/api/runs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
  return json<{ run_id: string }>(response)
}

export const getRun = async (runId: string) => json<Run>(await fetch(`/api/runs/${runId}`))

export const listRuns = async () => (await json<{ runs: RunListing[] }>(await fetch('/api/runs'))).runs

export const getDestination = async () => (await json<{ destination: string }>(await fetch('/api/destination'))).destination

export const fileUrl = (runId: string, name: 'shortlist.xlsx' | 'structure.html') => `/api/runs/${runId}/files/${name}`
